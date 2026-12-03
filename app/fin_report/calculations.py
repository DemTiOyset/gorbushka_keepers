from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_DOWN, Decimal
from typing import TypeVar

from app.fin_report.forecast import ForecastInput, ForecastResult, calculate_forecast
from app.fin_report.schemas import ImportedReport, ReportRow, Sale

ZERO = Decimal(0)
T = TypeVar("T", int, Decimal)


def known_sum(values: Iterable[T | None], zero: T) -> T | None:
    total = zero
    for value in values:
        if value is None:
            return None
        total += value
    return total


def historical_cost(
    history: Sequence[tuple[date, Decimal]], on: date | None
) -> Decimal | None:
    if on is None:
        return None
    return next((cost for start, cost in reversed(history) if start <= on), None)


def allocate(
    amount: Decimal, revenues: Mapping[str, Decimal | None]
) -> dict[str, Decimal] | None:
    if any(revenue is None for revenue in revenues.values()):
        return None
    weights = {
        sku: value for sku, value in revenues.items() if value is not None and value > 0
    }
    if not weights:
        return None
    quantum = Decimal(1).scaleb(min(-2, amount.as_tuple().exponent))
    total = sum(weights.values(), ZERO)
    exact = {sku: abs(amount) * weight / total for sku, weight in weights.items()}
    shares = {
        sku: value.quantize(quantum, rounding=ROUND_DOWN)
        for sku, value in exact.items()
    }
    remainder = int((abs(amount) - sum(shares.values(), ZERO)) / quantum)
    order = sorted(exact, key=lambda sku: (-(exact[sku] - shares[sku]), sku))
    for sku in order[:remainder]:
        shares[sku] += quantum
    return {sku: -value if amount < 0 else value for sku, value in shares.items()}


def _difference(left: Decimal | None, right: Decimal | None) -> Decimal | None:
    return left - right if left is not None and right is not None else None


@dataclass(frozen=True)
class Position:
    sale: Sale
    sold: int | None
    returned: int | None
    unredeemed: int | None
    cogs: Decimal | None
    loss: Decimal | None
    cost_unknown: bool


def _position(sale: Sale, unit_cost: Decimal | None) -> Position:
    events = set(sale.quantity_events)
    returned = sale.returned_quantity
    if returned is None and not events & {"returned"}:
        returned = 0
    unredeemed = sale.unredeemed_quantity
    if unredeemed is None and not events & {"unredeemed"}:
        unredeemed = 0
    delivered = sale.delivered_quantity
    if (
        delivered is None
        and sale.delivery_date is None
        and "unredeemed" in events
        and "delivered" not in events
    ):
        delivered = 0
    sold = (
        delivered - returned
        if delivered is not None and returned is not None and delivered >= returned
        else None
    )
    loss_quantity = (
        sale.loss_quantity
        if "lost_items" in events or sale.loss_quantity is not None
        else 0
    )
    cogs = (
        ZERO
        if sold == 0
        else unit_cost * sold
        if unit_cost is not None and sold is not None
        else None
    )
    loss = (
        ZERO
        if loss_quantity == 0
        else unit_cost * loss_quantity
        if unit_cost is not None and loss_quantity is not None
        else None
    )
    needs_cost = unit_cost is None and ((sold or 0) > 0 or (loss_quantity or 0) > 0)
    return Position(sale, sold, returned, unredeemed, cogs, loss, needs_cost)


def build_rows(
    imported: ImportedReport | None,
    date_from: date,
    date_to: date,
    today: date,
    purchases: Mapping[tuple[int, str], Decimal | None],
    history: Mapping[str, Sequence[tuple[date, Decimal]]],
    forecasts: Mapping[str, ForecastInput],
    order_forecasts: Mapping[tuple[int, str], ForecastResult],
) -> tuple[list[ReportRow], Decimal | None, list[str]]:
    """Use the sale's delivery cohort, then apply subsequent known events to it."""
    warnings = list(imported.warnings) if imported is not None else []
    by_sku: dict[str, list[Position]] = defaultdict(list)
    by_order: dict[int, list[Position]] = defaultdict(list)
    source_orders: dict[int, list[Sale]] = defaultdict(list)
    partial_deliveries: set[tuple[int, str]] = set()
    expense_only_skus: set[str] = set()
    direct: dict[str, list[Decimal | None]] = defaultdict(list)
    allocated_order: dict[str, list[Decimal | None]] = defaultdict(list)
    allocated_general: dict[str, list[Decimal | None]] = defaultdict(list)
    order_direct: dict[int, list[Decimal | None]] = defaultdict(list)
    order_shared: dict[int, list[Decimal | None]] = defaultdict(list)
    unallocated: list[Decimal | None] = []
    general: list[Decimal | None] = []

    def in_period(day: date | None) -> bool:
        return day is not None and date_from <= day <= date_to

    if imported is not None:
        for sale in imported.sales:
            source_orders[sale.order_id].append(sale)
            selected_days = {
                day: count
                for day, count in sale.delivery_quantities.items()
                if in_period(day)
            }
            if not (
                selected_days
                or in_period(sale.delivery_date)
                or (sale.delivery_date is None and in_period(sale.unredeemed_date))
            ):
                if sale.delivery_date is None and (
                    "delivered" in sale.quantity_events
                    or "returned" in sale.quantity_events
                ):
                    warnings.append(
                        "Некоторые доставки или возвраты не удалось отнести к периоду."
                    )
                continue
            if sale.delivery_date is None and selected_days:
                delivered = known_sum(selected_days.values(), 0)
                if (
                    selected_days != sale.delivery_quantities
                    or delivered != sale.delivered_quantity
                ):
                    partial_deliveries.add((sale.order_id, sale.shop_sku))
                    sale = sale.model_copy(
                        update={
                            "delivered_quantity": delivered,
                            "returned_quantity": 0
                            if sale.returned_quantity == 0
                            else None,
                            "total_accruals": None,
                            "total_refunds": None,
                            "other_adjustments": None,
                            "reconciliation_income": None,
                        }
                    )
                    warnings.append(
                        "SKU доставлен в разные даты. Суммы общей позиции не отнесены к одной части заказа."
                    )
            cost = purchases.get((sale.order_id, sale.shop_sku))
            costs = history.get(sale.shop_sku, ())
            per_date = {day: historical_cost(costs, day) for day in selected_days}
            if cost is None:
                cost = historical_cost(costs, sale.delivery_date)
                if (
                    sale.delivery_date is None
                    and per_date
                    and len(set(per_date.values())) == 1
                ):
                    cost = next(iter(per_date.values()))
            pos = _position(sale, cost)
            if (
                pos.cogs is None
                and sale.delivery_date is None
                and selected_days
                and pos.returned == 0
            ):
                cogs = known_sum(
                    (
                        per_date[day] * quantity
                        if per_date[day] is not None and quantity is not None
                        else None
                        for day, quantity in selected_days.items()
                    ),
                    ZERO,
                )
                if cogs is not None and pos.sold is not None:
                    pos = replace(pos, cogs=cogs, cost_unknown=False)
            by_sku[sale.shop_sku].append(pos)
            by_order[sale.order_id].append(pos)

        partial_orders = {order_id for order_id, _ in partial_deliveries}
        for fee in imported.expenses:
            if (
                fee.order_id in source_orders
                and fee.order_id not in by_order
                and fee.allocatable
            ):
                continue
            if fee.order_id not in by_order and not in_period(fee.service_date):
                if fee.service_date is None:
                    warnings.append(
                        "Есть расходы без проверяемой даты; они не отнесены к периоду."
                    )
                continue
            amount = fee.amount
            if amount is not None and amount < 0:
                warnings.append(
                    "Знак корректировки услуги не подтверждён; соответствующие издержки не определены."
                )
                amount = None
            if not fee.in_scope or not fee.allocatable:
                unallocated.append(amount)
                continue
            if fee.shop_sku is not None:
                if fee.order_id is not None:
                    if not any(
                        pos.sale.shop_sku == fee.shop_sku
                        for pos in by_order.get(fee.order_id, ())
                    ):
                        # A transaction with another delivery date is not a cost of this cohort.
                        continue
                    if (fee.order_id, fee.shop_sku) in partial_deliveries:
                        unallocated.append(amount)
                        direct[fee.shop_sku].append(None)
                        continue
                    order_direct[fee.order_id].append(amount)
                direct[fee.shop_sku].append(amount)
                expense_only_skus.add(fee.shop_sku)
            elif fee.order_id is not None:
                order_shared[fee.order_id].append(amount)
            else:
                general.append(amount)

        def spread(
            amount: Decimal | None,
            sales: Iterable[Sale],
            target: dict[str, list[Decimal | None]],
            eligible: set[str] | None = None,
        ) -> None:
            grouped: dict[str, list[Decimal | None]] = defaultdict(list)
            for sale in sales:
                grouped[sale.shop_sku].append(
                    _difference(sale.total_accruals, sale.total_refunds)
                )
            revenues = {sku: known_sum(values, ZERO) for sku, values in grouped.items()}
            shares = allocate(amount, revenues) if amount is not None else None
            if shares is None:
                unallocated.append(amount)
                if amount is None or amount != 0:
                    for sku in revenues:
                        if eligible is None or sku in eligible:
                            target[sku].append(None)
                return
            for sku, share in shares.items():
                if eligible is None or sku in eligible:
                    target[sku].append(share)

        for order_id, values in order_shared.items():
            if order_id in partial_orders:
                unallocated.append(known_sum(values, ZERO))
                for pos in by_order[order_id]:
                    allocated_order[pos.sale.shop_sku].append(None)
                continue
            spread(
                known_sum(values, ZERO),
                source_orders[order_id],
                allocated_order,
                {pos.sale.shop_sku for pos in by_order[order_id]},
            )
        if general:
            spread(
                known_sum(general, ZERO),
                (p.sale for positions in by_sku.values() for p in positions),
                allocated_general,
            )

        for order_id, positions in by_order.items():
            if order_id in partial_orders or len(positions) != len(
                source_orders[order_id]
            ):
                continue
            reference = imported.order_income.get(order_id)
            if reference is None and len(positions) == 1:
                reference = positions[0].sale.reconciliation_income
            if reference is None:
                continue
            revenue = known_sum((_net(p.sale) for p in positions), ZERO)
            expenses = known_sum(
                (*order_direct[order_id], *order_shared[order_id]), ZERO
            )
            calculated = _difference(revenue, expenses)
            if calculated is not None and abs(calculated - reference) > Decimal("0.01"):
                warnings.append(
                    "По части заказов доход отличается от сверки Маркета; состав услуг и даты могут различаться."
                )

    rows = []
    for sku in sorted(set(by_sku) | forecasts.keys() | expense_only_skus):
        positions = by_sku.get(sku, ())
        row = ReportRow(
            shop_sku=sku,
            offer_name=next(
                (p.sale.offer_name for p in positions if p.sale.offer_name), None
            ),
        )
        current_cost = historical_cost(history.get(sku, ()), today)
        row.cost_price = current_cost
        if sku in forecasts:
            inputs = forecasts[sku]
            row.offer_name = inputs.offer_name or row.offer_name
            row.cost_price = (
                current_cost if current_cost is not None else inputs.catalog_cost
            )
            row.selling_price = inputs.selling_price
            projection = calculate_forecast(inputs, current_cost)
            for field in (
                "expected_marketplace_income",
                "expected_total_expenses",
                "expected_total_expenses_min",
                "expected_total_expenses_max",
                "expected_profit",
                "expected_profit_min",
                "expected_profit_max",
                "expected_profit_margin",
            ):
                setattr(row, field, getattr(projection, field))
            row.warnings.extend(projection.warnings)
        if imported is not None:
            _actual(
                row,
                positions,
                direct[sku],
                allocated_order[sku],
                allocated_general[sku],
                order_forecasts,
            )
        rows.append(row)
    if unallocated:
        warnings.append(
            "Часть расходов осталась нераспределённой: нет надёжной привязки, полной базы выручки или суммы."
        )
    return (
        rows,
        known_sum(unallocated, ZERO) if imported is not None else None,
        list(dict.fromkeys(warnings)),
    )


def _net(sale: Sale) -> Decimal | None:
    subtotal = _difference(sale.total_accruals, sale.total_refunds)
    return (
        subtotal + sale.other_adjustments
        if subtotal is not None and sale.other_adjustments is not None
        else None
    )


def _actual(
    row: ReportRow,
    positions: Sequence[Position],
    direct: list,
    allocated_order: list,
    allocated_general: list,
    order_forecasts: Mapping[tuple[int, str], ForecastResult],
) -> None:
    row.sold_quantity = known_sum((p.sold for p in positions), 0)
    row.returned_quantity = known_sum((p.returned for p in positions), 0)
    row.unredeemed_quantity = known_sum((p.unredeemed for p in positions), 0)
    row.total_accruals = known_sum((p.sale.total_accruals for p in positions), ZERO)
    row.total_refunds = known_sum((p.sale.total_refunds for p in positions), ZERO)
    row.other_adjustments = known_sum(
        (p.sale.other_adjustments for p in positions), ZERO
    )
    row.net_accruals = known_sum((_net(p.sale) for p in positions), ZERO)
    row.total_cost_price = known_sum((p.cogs for p in positions), ZERO)
    row.inventory_losses = known_sum((p.loss for p in positions), ZERO)
    row.direct_product_expenses = known_sum(direct, ZERO)
    row.allocated_order_expenses = known_sum(allocated_order, ZERO)
    row.allocated_general_expenses = known_sum(allocated_general, ZERO)
    row.total_expenses = known_sum(
        (
            row.direct_product_expenses,
            row.allocated_order_expenses,
            row.allocated_general_expenses,
        ),
        ZERO,
    )
    row.net_marketplace_income = _difference(row.net_accruals, row.total_expenses)
    costs = known_sum((row.total_cost_price, row.inventory_losses), ZERO)
    row.actual_profit = _difference(row.net_marketplace_income, costs)
    row.missing_cost_order_ids = sorted(
        {p.sale.order_id for p in positions if p.cost_unknown}
    )
    if row.missing_cost_order_ids:
        row.warnings.append("Не указана историческая себестоимость по части заказов.")
    if row.sold_quantity is None:
        row.warnings.append(
            "Недостаточно данных о доставленных или возвращённых единицах."
        )
    if positions and row.net_accruals is None:
        row.warnings.append(
            "Не все начисления, возвраты или корректировки подтверждены выгрузкой."
        )
    if row.inventory_losses is None:
        row.warnings.append(
            "Неизвестны количество или себестоимость утраченных единиц."
        )
    if allocated_order or allocated_general:
        row.warnings.append(
            "Часть расходов распределена по доле выручки, не выставлена Маркетом на этот SKU."
        )
    if (
        row.actual_profit is not None
        and row.net_accruals is not None
        and row.net_accruals > 0
    ):
        row.actual_profit_margin = row.actual_profit * 100 / row.net_accruals
    if row.sold_quantity is None or row.sold_quantity <= 0:
        return
    sold = row.sold_quantity
    if row.actual_profit is not None:
        row.actual_profit_per_unit = row.actual_profit / sold

    def historical_sum(field: str) -> Decimal | None:
        values = []
        for pos in positions:
            if not pos.sold:
                continue
            snapshot = order_forecasts.get((pos.sale.order_id, row.shop_sku))
            expected = getattr(snapshot, field) if snapshot is not None else None
            values.append(expected * pos.sold if expected is not None else None)
        return known_sum(values, ZERO)

    historical_profit = historical_sum("expected_profit")
    historical_expenses = historical_sum("expected_marketplace_expenses")
    if historical_profit is None:
        row.warnings.append(
            "Нет точечного прогноза на момент оформления для всех реализованных единиц."
        )
    row.profit_deviation = _difference(
        row.actual_profit_per_unit,
        historical_profit / sold if historical_profit is not None else None,
    )
    expense_delta = _difference(row.total_expenses, historical_expenses)
    row.expenses_deviation = expense_delta / sold if expense_delta is not None else None
