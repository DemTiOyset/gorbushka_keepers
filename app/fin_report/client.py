import asyncio
import json
import zipfile
from datetime import date
from io import BytesIO

import httpx

from app.fin_report.schemas import AccrualTransaction

BASE_URL = "https://api.partner.market.yandex.ru"


class YandexMarketReportError(Exception):
    """Ошибка при получении финансового отчёта."""


async def get_accruals_report(
    api_key: str,
    business_id: int,
    date_from: date,
    date_to: date,
    timeout: float = 30.0,
    poll_interval: float = 5.0,
    max_wait: float = 600.0,
) -> list[AccrualTransaction]:
    """
    Генерирует united-netting и возвращает строки начислений
    из netting_report_accruals.

    Период date_from — date_to включительно.
    """

    if date_from > date_to:
        raise ValueError("date_from не может быть позже date_to")

    if (date_to - date_from).days > 92:
        raise ValueError("Период отчёта не должен превышать 3 месяца")

    headers = {
        "Api-Key": api_key,
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        follow_redirects=True,
    ) as client:
        # 1. Запускаем генерацию отчёта
        response = await client.post(
            f"{BASE_URL}/v2/reports/united-netting/generate",
            params={"format": "JSON"},
            headers=headers,
            json={
                "businessId": business_id,
                "dateFrom": date_from.isoformat(),
                "dateTo": date_to.isoformat(),
            },
        )
        response.raise_for_status()

        generate_data = response.json()

        if generate_data.get("status") != "OK":
            raise YandexMarketReportError(
                f"Не удалось запустить отчёт: {generate_data}"
            )

        report_id = generate_data.get("result", {}).get("reportId")

        if not report_id:
            raise YandexMarketReportError(
                f"В ответе отсутствует reportId: {generate_data}"
            )

        # 2. Ожидаем завершения генерации
        elapsed = 0.0

        while elapsed < max_wait:
            await asyncio.sleep(poll_interval)
            elapsed += poll_interval

            response = await client.get(
                f"{BASE_URL}/v2/reports/info/{report_id}",
                headers=headers,
            )
            response.raise_for_status()

            report_data = response.json()
            result = report_data.get("result", {})
            status = result.get("status")

            if status == "DONE":
                download_url = result.get("file")
                break

            if status == "FAILED":
                raise YandexMarketReportError(
                    f"Маркет не смог сформировать отчёт: {result}"
                )

            if status not in {"PENDING", "PROCESSING"}:
                raise YandexMarketReportError(f"Неизвестный статус отчёта: {result}")

        else:
            raise TimeoutError(f"Отчёт {report_id} не сформирован за {max_wait} секунд")

        if not download_url:
            raise YandexMarketReportError(
                "Отчёт готов, но ссылка на скачивание отсутствует"
            )

        # 3. Скачиваем ZIP-архив
        # Ссылка подписанная, поэтому API-Key здесь не передаём.
        response = await client.get(download_url)
        response.raise_for_status()

        archive = BytesIO(response.content)

        # 4. Извлекаем JSON с начислениями
        with zipfile.ZipFile(archive) as zip_file:
            files = zip_file.namelist()

            accrual_file = next(
                (
                    name
                    for name in files
                    if name.rsplit("/", 1)[-1].startswith("netting_report_accruals")
                    and name.endswith(".json")
                ),
                None,
            )

            if accrual_file is None:
                raise YandexMarketReportError(
                    f"Файл начислений не найден. Содержимое архива: {files}"
                )

            raw_data = zip_file.read(accrual_file)

            # Decimal лучше сохранять при десериализации JSON.
            from decimal import Decimal

            data = json.loads(
                raw_data,
                parse_float=Decimal,
            )

        if isinstance(data, dict):
            data = data.get("result", data.get("items", []))

        return [AccrualTransaction.model_validate(item) for item in data]
