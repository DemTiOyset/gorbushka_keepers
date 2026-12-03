"""Current per-offer forecasts in rubles, not settlement or historical data."""

import json
from collections.abc import Collection
from decimal import Decimal
from itertools import batched

import httpx
from pydantic import BaseModel, Field

_BASE_URL = "https://api.partner.market.yandex.ru"
_CURRENCY = "RUR"
_CAMPAIGN_LIMIT = 200
_MAPPING_LIMIT = 100
_TARIFF_LIMIT = 200
_DIMENSIONS = ("length", "width", "height", "weight")
_TARIFF_TYPES = frozenset(
    {
        "AGENCY_COMMISSION",
        "PAYMENT_TRANSFER",
        "FEE",
        "DELIVERY_TO_CUSTOMER",
        "CROSSREGIONAL_DELIVERY",
        "EXPRESS_DELIVERY",
        "SORTING",
        "MIDDLE_MILE",
        "ITEM_BOOKING",
    }
)


class ForecastInput(BaseModel):
    offer_name: str | None = None
    selling_price: Decimal | None = None
    catalog_cost: Decimal | None = None
    extra_expenses: Decimal | None = None
    marketplace_expenses_min: Decimal | None = None
    marketplace_expenses_max: Decimal | None = None
    warnings: list[str] = Field(default_factory=list)


class ForecastResult(BaseModel):
    expected_total_expenses: Decimal | None = None
    expected_total_expenses_min: Decimal | None = None
    expected_total_expenses_max: Decimal | None = None
    expected_marketplace_income: Decimal | None = None
    expected_profit: Decimal | None = None
    expected_profit_margin: Decimal | None = None
    expected_profit_min: Decimal | None = None
    expected_profit_max: Decimal | None = None
    expected_marketplace_expenses: Decimal | None = None
    warnings: list[str] = Field(default_factory=list)


def calculate_forecast(
    inputs: ForecastInput, cost_price: Decimal | None
) -> ForecastResult:
    """Use explicit unit cost before current catalog cost; margin is a percentage.

    Marketplace income is the sale price less calculated Market fees, not a
    payout. Total expenses include Market fees and non-overlapping extra
    expenses; profit subtracts both total expenses and unit cost. Missing
    costs are not treated as zero.
    """
    result = ForecastResult(warnings=inputs.warnings.copy())
    price = _amount(inputs.selling_price)
    cost = _amount(inputs.catalog_cost if cost_price is None else cost_price)
    extra = _amount(inputs.extra_expenses)
    lower = _amount(inputs.marketplace_expenses_min)
    upper = _amount(inputs.marketplace_expenses_max)

    if price is None:
        result.warnings.append("Неизвестна цена продажи.")
    if cost is None:
        result.warnings.append("Неизвестна себестоимость.")
    if extra is None:
        result.warnings.append(
            "Неизвестны дополнительные расходы вне калькулятора Маркета."
        )
    if lower is None or upper is None or lower > upper:
        result.warnings.append("Неизвестен корректный диапазон расходов Маркета.")
        return result
    if lower == upper:
        result.expected_marketplace_expenses = lower
        if price is not None:
            result.expected_marketplace_income = price - lower
    else:
        result.warnings.append("У тарифов Маркета есть варианты; рассчитан диапазон.")

    if extra is None:
        return result
    total_min = lower + extra
    total_max = upper + extra
    result.expected_total_expenses_min = total_min
    result.expected_total_expenses_max = total_max
    if lower == upper:
        result.expected_total_expenses = total_min
    if price is not None and cost is not None:
        result.expected_profit_min = price - total_max - cost
        result.expected_profit_max = price - total_min - cost
        if lower == upper:
            result.expected_profit = result.expected_profit_min
            if price > 0:
                result.expected_profit_margin = result.expected_profit * 100 / price
            else:
                result.warnings.append("Маржа не определена при нулевой цене продажи.")
    return result


def _object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _amount(value: object, *, positive: bool = False) -> Decimal | None:
    # The API schema uses JSON numbers, not strings or booleans.
    if type(value) is int:
        value = Decimal(value)
    if not isinstance(value, Decimal) or not value.is_finite():
        return None
    if value < 0 or (positive and value == 0):
        return None
    return value


def _money(
    value: object, field: str, warnings: list[str], *, positive: bool = False
) -> Decimal | None:
    if value is None:
        return None
    money = _object(value)
    amount = _amount(money.get("value"), positive=positive)
    if amount is None or money.get("currencyId") != _CURRENCY:
        warnings.append(f"Некорректная сумма или валюта {field}: ожидается RUR.")
        return None
    return amount


def _numeric_json(value: object) -> str:
    """Encode validated request Decimals as unquoted JSON numbers."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, list):
        return "[" + ",".join(_numeric_json(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{"
            + ",".join(
                f"{json.dumps(key)}:{_numeric_json(item)}"
                for key, item in value.items()
            )
            + "}"
        )
    return json.dumps(value, allow_nan=False)


async def _post_result(
    client: httpx.AsyncClient, path: str, **kwargs
) -> dict[str, object]:
    response = await client.post(path, **kwargs)
    response.raise_for_status()
    payload = _object(response.json(parse_float=Decimal, parse_constant=Decimal))
    result = payload.get("result")
    if payload.get("status") != "OK" or not isinstance(result, dict):
        raise ValueError(f"Market API {path}: expected an OK response with result")
    return result


def _rows(result: dict[str, object], key: str) -> list[object]:
    rows = result.get(key)
    if not isinstance(rows, list):
        raise ValueError(f"Market API: expected result.{key} to be an array")
    return rows


def _index(
    rows: list[object], *, nested_offer: bool = False
) -> dict[str, dict[str, object]]:
    index = {}
    for value in rows:
        row = _object(value)
        offer = _object(row.get("offer")) if nested_offer else row
        sku = offer.get("offerId")
        if not isinstance(sku, str) or not sku:
            raise ValueError("Market API: expected an offerId for each catalog row")
        index[sku] = row
    return index


async def _campaign_offers(
    client: httpx.AsyncClient, campaign_id: int, skus: list[str] | None
) -> dict[str, dict[str, object]]:
    path = f"/v2/campaigns/{campaign_id}/offers"
    offers = {}
    if skus is not None:
        for batch in batched(skus, _CAMPAIGN_LIMIT):
            result = await _post_result(client, path, json={"offerIds": batch})
            offers.update(_index(_rows(result, "offers")))
        return offers

    params: dict[str, int | str] = {"limit": _CAMPAIGN_LIMIT}
    seen_tokens: set[str] = set()
    while True:
        result = await _post_result(client, path, params=params, json={})
        offers.update(_index(_rows(result, "offers")))
        paging = result.get("paging")
        if paging is not None and not isinstance(paging, dict):
            raise ValueError("Market API: expected result.paging to be an object")
        token = paging.get("nextPageToken") if paging is not None else None
        if token is None or token == "":
            return offers
        if not isinstance(token, str) or token in seen_tokens:
            raise ValueError("Market API: invalid or repeated nextPageToken")
        seen_tokens.add(token)
        params["pageToken"] = token


def _tariff_offer(
    item: ForecastInput, offer: dict[str, object], mapping: dict[str, object]
) -> dict[str, int | Decimal] | None:
    category = mapping.get("marketCategoryId")
    if category is None:
        category = offer.get("marketCategoryId")
    if type(category) is not int or category <= 0:
        item.warnings.append(
            "Для калькулятора не указана корректная категория Маркета."
        )
        return None

    dimensions = _object(offer.get("weightDimensions"))
    if item.selling_price is None:
        return None
    payload: dict[str, int | Decimal] = {
        "categoryId": category,
        "price": item.selling_price,
        "quantity": 1,
    }
    for key in _DIMENSIONS:
        amount = _amount(dimensions.get(key), positive=True)
        if amount is None:
            item.warnings.append(
                f"Для калькулятора отсутствует корректный размер или вес ({key})."
            )
            return None
        payload[key] = amount
    return payload


def _tariff_bounds(row: object, warnings: list[str]) -> tuple[Decimal, Decimal] | None:
    tariffs = _object(row).get("tariffs")
    if not isinstance(tariffs, list) or not tariffs:
        warnings.append("Калькулятор не вернул тарифы; расходы Маркета неизвестны.")
        return None
    alternatives: dict[str, list[Decimal]] = {}
    for value in tariffs:
        tariff = _object(value)
        kind = tariff.get("type")
        amount = _amount(tariff.get("amount"))
        if (
            not isinstance(kind, str)
            or kind not in _TARIFF_TYPES
            or tariff.get("currency") != _CURRENCY
            or amount is None
        ):
            warnings.append(
                "Калькулятор вернул неизвестный тип, валюту или сумму тарифа."
            )
            return None
        alternatives.setdefault(kind, []).append(amount)
    return (
        sum((min(values) for values in alternatives.values()), Decimal(0)),
        sum((max(values) for values in alternatives.values()), Decimal(0)),
    )


async def fetch_forecasts(
    api_key: str,
    business_id: int,
    campaign_id: int,
    skus: Collection[str] | None = None,
) -> dict[str, ForecastInput]:
    """Fetch current forecast inputs using the three official Partner API methods.

    An explicit SKU absent from the campaign gets an input without a selling
    price, even if it is in the business catalog. The two assortment methods
    do not expose sale quanta: tariffs use the documented quantity=1 scenario.
    HTTP and top-level API errors propagate instead of returning an empty report.
    """
    requested = sorted(set(skus)) if skus is not None else None
    if requested == []:
        return {}

    async with httpx.AsyncClient(
        base_url=_BASE_URL, headers={"Api-Key": api_key}, timeout=30.0
    ) as client:
        campaign = await _campaign_offers(client, campaign_id, requested)
        selected = requested if requested is not None else list(campaign)
        catalog: dict[str, dict[str, object]] = {}
        for batch in batched(selected, _MAPPING_LIMIT):
            result = await _post_result(
                client,
                f"/v2/businesses/{business_id}/offer-mappings",
                json={"offerIds": batch},
            )
            catalog.update(_index(_rows(result, "offerMappings"), nested_offer=True))

        inputs: dict[str, ForecastInput] = {}
        pending: list[tuple[str, dict[str, int | Decimal]]] = []
        for sku in selected:
            details = catalog.get(sku, {})
            offer = _object(details.get("offer"))
            name = offer.get("name")
            item = inputs[sku] = ForecastInput(
                offer_name=name if isinstance(name, str) else None
            )
            if not offer:
                item.warnings.append("SKU не найден в каталоге бизнеса.")
            item.catalog_cost = _money(
                offer.get("purchasePrice"), "purchasePrice", item.warnings
            )
            item.extra_expenses = _money(
                offer.get("additionalExpenses"), "additionalExpenses", item.warnings
            )
            if item.extra_expenses is not None:
                item.warnings.append(
                    "additionalExpenses считается суммой расходов вне калькулятора и "
                    "себестоимости; состав расходов Маркет не подтверждает."
                )

            placement = campaign.get(sku)
            if placement is None:
                item.warnings.append("SKU не найден в ассортименте магазина.")
                continue
            price_field = (
                "campaignPrice"
                if placement.get("campaignPrice") is not None
                else "basicPrice"
            )
            item.selling_price = _money(
                placement.get(price_field), price_field, item.warnings, positive=True
            )
            if item.selling_price is None:
                item.warnings.append("Нет корректной цены продажи магазина.")
            payload = _tariff_offer(item, offer, _object(details.get("mapping")))
            if payload is not None:
                pending.append((sku, payload))

        for batch in batched(pending, _TARIFF_LIMIT):
            result = await _post_result(
                client,
                "/v2/tariffs/calculate",
                headers={"Content-Type": "application/json"},
                content=_numeric_json(
                    {
                        "parameters": {
                            "campaignId": campaign_id,
                            "currency": _CURRENCY,
                        },
                        "offers": [offer for _, offer in batch],
                    }
                ),
            )
            rows = result.get("offers")
            # Order is guaranteed by the contract, but a truncated response is ambiguous.
            if not isinstance(rows, list) or len(rows) != len(batch):
                for sku, _ in batch:
                    inputs[sku].warnings.append(
                        "Число результатов калькулятора не совпало с запросом."
                    )
                continue
            for (sku, _), row in zip(batch, rows, strict=True):
                item = inputs[sku]
                bounds = _tariff_bounds(row, item.warnings)
                if bounds is not None:
                    item.marketplace_expenses_min, item.marketplace_expenses_max = (
                        bounds
                    )
                    item.warnings.append(
                        "Тарифы приблизительны; квант продажи принят равным 1, "
                        "фактический квант из ассортимента неизвестен."
                    )
    return inputs
