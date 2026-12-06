import asyncio
from collections.abc import Collection
from datetime import date, datetime, timedelta, timezone
from typing import Literal, cast
from uuid import UUID, uuid4

import httpx
from sqlalchemy import func, select

from app.fin_report.calculations import build_rows, historical_cost
from app.fin_report.client import MarketFinanceClient, YandexMarketReportError
from app.fin_report.exceptions import (
    CostHistoryAccessDeniedError,
    PurchaseNotFoundError,
)
from app.fin_report.forecast import (
    ForecastInput,
    ForecastResult,
    calculate_forecast,
    fetch_forecasts,
)
from app.fin_report.imports import finance_columns, normalize_campaign
from app.fin_report.queue import FinanceSyncDispatcherInterface
from app.fin_report.repo import FinanceRepository
from app.fin_report.schemas import (
    CostPriceEntry,
    FinanceReportResponse,
    ImportedReport,
    JobStatus,
    OrderSummary,
    PurchaseItem,
    PurchaseOrder,
    PurchaseValues,
    ReportPeriod,
)
from app.infrastructure.models.finance import FinanceSyncJob

MARKET_TZ = timezone(timedelta(hours=3), "MSK")
LOOKBACK_DAYS = 30


def market_today() -> date:
    return datetime.now(MARKET_TZ).date()


def validate_period(period: ReportPeriod, today: date, *, sync: bool = True) -> None:
    if period.date_from > period.date_to or period.date_to > today:
        raise ValueError(
            "Укажите корректные даты: начало не позже конца, конец не позже сегодня."
        )
    if (period.date_to - period.date_from).days > 91:
        raise ValueError("Выберите период не более 92 дней.")
    if sync and (today - period.date_from).days > 335:
        raise ValueError(
            "Новая выгрузка доступна не ранее 335 дней назад. Лимит подписки Маркета может быть строже."
        )


def report_plan(date_from: date, through: date) -> list[dict]:
    def task(kind: str, start: date, end: date) -> dict:
        return {"kind": kind, "from": start.isoformat(), "to": end.isoformat()}

    scan_start = date_from - timedelta(days=LOOKBACK_DAYS)
    plan = [task("united-orders", scan_start, through)]
    start = date_from.replace(day=1)
    while start <= through:
        following = (start + timedelta(days=32)).replace(day=1)
        plan.append(
            task(
                "goods-realization", start, min(through, following - timedelta(days=1))
            )
        )
        start = following
    start = scan_start
    while start <= through:
        end = min(start + timedelta(days=83), through)
        plan.append(task("united-marketplace-services", start, end))
        start = end + timedelta(days=1)
    return plan


def _status(job: FinanceSyncJob, message: str | None = None) -> JobStatus:
    return JobStatus(
        id=job.id,
        status=cast(Literal["pending", "done", "failed"], job.status),
        completed=job.state["completed"],
        total=len(job.state["plan"]),
        message=job.message if message is None else message,
    )


class FinanceService:
    def __init__(
        self,
        repo: FinanceRepository,
        business_id: int,
        campaign_ids: Collection[int],
        api_key: str | None,
        *,
        dispatcher: FinanceSyncDispatcherInterface | None = None,
        can_edit_cost_history: bool = False,
    ) -> None:
        self.repo = repo
        self.business_id = business_id
        self.campaign_ids = frozenset(campaign_ids)
        self.api_key = api_key
        self.dispatcher = dispatcher
        self.can_edit_cost_history = can_edit_cost_history

    async def list_purchase_orders(self, campaign_id: int) -> list[OrderSummary]:
        orders = await self.repo.list_orders(self.business_id, campaign_id)
        return [OrderSummary.model_validate(order) for order in orders]

    async def get_purchase_order(
        self, campaign_id: int, order_id: int
    ) -> PurchaseOrder:
        items = await self.repo.order_items(self.business_id, campaign_id, order_id)
        if not items:
            raise PurchaseNotFoundError(
                "Заказ или его позиции не найдены в этом магазине."
            )

        return PurchaseOrder(
            order_id=order_id,
            campaign_id=campaign_id,
            items=[PurchaseItem.model_validate(items[sku]) for sku in sorted(items)],
        )

    async def update_purchase_item(
        self, campaign_id: int, order_id: int, values: PurchaseValues
    ) -> PurchaseItem:
        items = await self.repo.order_items(self.business_id, campaign_id, order_id)
        item = items.get(values.shop_sku)
        if item is None:
            raise PurchaseNotFoundError("Позиция не найдена в этом заказе.")

        await self.repo.put_purchase(
            self.business_id,
            campaign_id,
            order_id,
            values.shop_sku,
            values.supplier,
            values.cost_price,
            datetime.now(timezone.utc),
        )
        await self.repo.commit()
        return PurchaseItem.model_validate(item | values.model_dump())

    async def update_cost_history(self, entry: CostPriceEntry) -> CostPriceEntry:
        if not self.can_edit_cost_history:
            raise CostHistoryAccessDeniedError

        await self.repo.put_cost_price(
            self.business_id, entry.shop_sku, entry.effective_from, entry.cost_price
        )
        await self.repo.commit()
        return entry

    async def report(self, period: ReportPeriod) -> FinanceReportResponse:
        store = (self.business_id, period.campaign_id)
        snapshot = await self.repo.get_report(*store, period.date_from, period.date_to)
        imported = ImportedReport.model_validate(snapshot.data) if snapshot else None
        orders = {sale.order_id for sale in imported.sales} if imported else set()
        forecasts = await self.repo.forecasts(*store)
        inputs = {
            sku: ForecastInput.model_validate(value.data)
            for sku, value in forecasts.items()
        }
        skus = inputs.keys() | (
            {sale.shop_sku for sale in imported.sales}
            | {fee.shop_sku for fee in imported.expenses if fee.shop_sku is not None}
            if imported
            else set()
        )
        history = await self.repo.price_history(self.business_id, skus)
        sources = await self.repo.purchase_map(*store, orders)
        order_sources = await self.repo.order_forecasts(*store, orders)
        rows, unallocated, warnings = build_rows(
            imported,
            period.date_from,
            period.date_to,
            market_today(),
            {key: value.cost_price for key, value in sources.items()},
            history,
            inputs,
            {
                key: ForecastResult.model_validate(value.data)
                for key, value in order_sources.items()
            },
        )
        if snapshot is None:
            warnings.append("Для этих дат ещё нет снимка. Загрузите данные Маркета.")
        else:
            warnings.append(
                "Маржинальная прибыль предварительная: поздние операции появятся после повторной загрузки. Налоги, внешние фактические расходы и банковские выплаты не включены."
            )
            if (
                imported
                and imported.data_through
                and imported.data_through < market_today()
            ):
                warnings.append(
                    "После последней даты выгрузки могли появиться новые операции."
                )
        return FinanceReportResponse(
            **period.model_dump(),
            business_id=self.business_id,
            partner_id=snapshot.partner_id if snapshot else None,
            synced_at=snapshot.synced_at if snapshot else None,
            data_through=imported.data_through if imported else None,
            warnings=warnings,
            rows=rows,
            unallocated_expenses=unallocated,
        )

    async def start(self, period: ReportPeriod) -> JobStatus:
        now = datetime.now(timezone.utc)
        through = now.astimezone(MARKET_TZ).date()
        worker_token = str(uuid4())
        plan = report_plan(period.date_from, through)
        state = {
            "plan": plan,
            "completed": 0,
            "reports": {},
            "through": through.isoformat(),
            "worker_token": worker_token,
        }
        job = await self.repo.begin_job(
            self.business_id,
            period.campaign_id,
            period.date_from,
            period.date_to,
            state,
            now,
        )
        if now - job.created_at > timedelta(hours=12):
            # Lock before expiring: another request might already have finished it.
            job = await self.repo.get_job(self.business_id, job.id, for_update=True)
            if job is not None and job.status == "pending":
                self._fail(job, "Срок синхронизации истёк. Запущена новая загрузка.")
                await self.repo.session.flush()
            job = await self.repo.begin_job(
                self.business_id,
                period.campaign_id,
                period.date_from,
                period.date_to,
                state,
                now,
            )
        elif job.state.get("worker_token") != worker_token:
            job.state = job.state | {"worker_token": worker_token}
        await self.repo.session.commit()
        if self.dispatcher is not None:
            await self.dispatcher.enqueue(job.id, worker_token)
        return _status(job)

    async def status(self, job_id: UUID) -> JobStatus | None:
        job = await self.repo.get_job(self.business_id, job_id)
        if job is None or job.campaign_id not in self.campaign_ids:
            return None
        return _status(job)

    async def advance(
        self, job_id: UUID, *, worker_token: str | None = None
    ) -> JobStatus | None:
        # One advance per business across worker processes. This also serializes report generation on the free tier.
        locked = await self.repo.session.scalar(
            select(func.pg_try_advisory_xact_lock(self.business_id))
        )
        job = await self.repo.get_job(self.business_id, job_id, for_update=bool(locked))
        if job is None or job.campaign_id not in self.campaign_ids:
            return None
        if worker_token is not None and job.state.get("worker_token") != worker_token:
            return None
        if job.status != "pending" or not locked:
            return _status(job)
        now = datetime.now(timezone.utc)
        if now - job.created_at > timedelta(hours=12):
            self._fail(job, "Срок синхронизации истёк. Начните загрузку заново.")
        else:
            await self._advance(job, now)
        await self.repo.session.commit()
        return _status(job)

    @staticmethod
    def _fail(job: FinanceSyncJob, message: str) -> None:
        job.status = "failed"
        job.message = message
        job.state = {"plan": job.state["plan"], "completed": job.state["completed"]}

    async def _advance(self, job: FinanceSyncJob, now: datetime) -> None:
        state = dict(job.state)
        if retry := state.get("retry_at"):
            if now < datetime.fromisoformat(retry):
                return
        if self.api_key is None:
            self._fail(job, "API-ключ Маркета не настроен.")
            return
        if state["completed"] == len(state["plan"]):
            await self._publish(job, now)
            return
        task = state["plan"][state["completed"]]
        client = MarketFinanceClient(self.api_key)
        kind = task["kind"]
        try:
            if report_id := state.get("report_id"):
                sheets = await client.read_report(report_id, kind)
                if sheets is None:
                    return
                reports = dict(state["reports"])
                compact = await asyncio.to_thread(finance_columns, sheets)
                reports[kind] = [*reports.get(kind, []), compact]
                state["reports"] = reports
                state["completed"] += 1
                state.pop("report_id")
                state.pop("report_started_at", None)
            else:
                jobs = await self.repo.active_jobs(self.business_id, job.id)
                if any(
                    other.state.get("report_id")
                    and other.state.get("report_started_at")
                    and now - datetime.fromisoformat(other.state["report_started_at"])
                    < timedelta(minutes=15)
                    for other in jobs
                ):
                    job.message = "Маркет ещё готовит другой отчёт. Ожидаем свободного места в очереди."
                    return
                state["report_id"] = await client.start_report(
                    kind,
                    self.business_id,
                    job.campaign_id,
                    date.fromisoformat(task["from"]),
                    date.fromisoformat(task["to"]),
                )
                state["report_started_at"] = now.isoformat()
        except YandexMarketReportError as exc:
            if exc.status_code in {420, 429, 500, 502, 503, 504}:
                state["retry_at"] = (
                    now
                    + timedelta(seconds=125 if exc.status_code in {420, 429} else 20)
                ).isoformat()
                job.state = state
                job.message = "Маркет ограничил частоту запросов или временно недоступен. Загрузка продолжится автоматически."
            else:
                detail = (
                    " Проверьте права ключа, период и подписку Маркета."
                    if exc.status_code in {400, 401, 403, 404}
                    else " Попробуйте сократить период или повторить загрузку."
                )
                self._fail(job, f"Не удалось получить отчёт {kind}.{detail}")
            return
        state.pop("retry_at", None)
        job.state = state
        job.message = None

    async def _publish(self, job: FinanceSyncJob, now: datetime) -> None:
        indexes: dict[str, int] = {}
        coverage: dict[str, bool] = {}
        reports = job.state["reports"]
        for task in job.state["plan"]:
            kind = task["kind"]
            index = indexes.get(kind, 0)
            coverage[f"{kind}:{task['from']}"] = any(reports[kind][index].values())
            indexes[kind] = index + 1
        previous = await self.repo.get_report(
            self.business_id, job.campaign_id, job.date_from, job.date_to
        )
        if previous is not None and any(
            populated and not coverage.get(window)
            for window, populated in previous.data.get("source_windows", {}).items()
        ):
            self._fail(
                job,
                "Маркет вернул пустую выгрузку вместо ранее полученных данных. Предыдущий снимок сохранён; повторите загрузку позже.",
            )
            return
        try:
            source = await asyncio.to_thread(
                normalize_campaign,
                self.business_id,
                job.campaign_id,
                job.state["reports"],
            )
            imported = ImportedReport.model_validate(
                source
                | {"data_through": job.state["through"], "source_windows": coverage}
            )
        except (ValueError, YandexMarketReportError):
            self._fail(
                job,
                "Не удалось проверить структуру или принадлежность данных Маркета. Предыдущий снимок сохранён.",
            )
            return
        imported.warnings.append(
            "Доставки относятся к выбранному периоду; расходы по их заказам учитываются из окна, начинающегося за 30 дней до периода. Общие расходы относятся по дате услуги."
        )
        skus = {
            sale.shop_sku
            for sale in imported.sales
            if sale.delivery_date is not None
            and job.date_from <= sale.delivery_date <= job.date_to
        }
        try:
            assert self.api_key is not None
            async with asyncio.timeout(25):
                current = await fetch_forecasts(
                    self.api_key, self.business_id, job.campaign_id
                )
        except (httpx.HTTPError, TimeoutError, ValueError):
            imported.warnings.append(
                "Текущие цены или тарифы не обновлены. Если есть ранее загруженный прогноз, он может быть устаревшим."
            )
        else:
            # The catalog can remove a SKU after a completed sale; invalidate its old projection.
            for sku in skus - current.keys():
                current[sku] = ForecastInput(
                    warnings=["SKU отсутствует в текущем ассортименте магазина."]
                )
            observed_at = datetime.now(timezone.utc)
            await self.repo.save_forecasts(
                self.business_id,
                job.campaign_id,
                observed_at,
                {sku: item.model_dump(mode="json") for sku, item in current.items()},
            )
        await self.repo.save_report(
            self.business_id,
            job.campaign_id,
            job.date_from,
            job.date_to,
            imported.partner_id,
            now,
            imported.model_dump(mode="json"),
        )
        job.status = "done"
        job.message = None
        job.state = {"plan": job.state["plan"], "completed": job.state["completed"]}


async def capture_order_forecast(
    repo: FinanceRepository,
    business_id: int,
    campaign_id: int,
    order_id: int,
    shop_skus: Collection[str],
    placed_at: datetime,
) -> None:
    if not shop_skus:
        return
    cached = await repo.forecasts(business_id, campaign_id)
    day = placed_at.astimezone(MARKET_TZ).date()
    history = await repo.price_history(business_id, shop_skus)
    snapshots = {}
    for sku in set(shop_skus) & cached.keys():
        entry = cached[sku]
        age = placed_at - entry.observed_at
        if not timedelta(0) <= age <= timedelta(days=1):
            continue
        inputs = ForecastInput.model_validate(entry.data)
        projection = calculate_forecast(
            inputs, historical_cost(history.get(sku, ()), day)
        )
        projection.warnings.append(
            "Снимок по последнему наблюдению цены и тарифов за сутки до оформления."
        )
        snapshots[sku] = projection.model_dump(mode="json") | {
            "source_observed_at": entry.observed_at.isoformat()
        }
    await repo.save_order_forecasts(
        business_id, campaign_id, order_id, snapshots, placed_at
    )
