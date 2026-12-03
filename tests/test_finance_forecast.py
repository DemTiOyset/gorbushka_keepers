import json
from decimal import Decimal as D

import httpx
import pytest

from app.fin_report import forecast
from app.fin_report.forecast import ForecastInput, calculate_forecast, fetch_forecasts

_CAMPAIGN = "/v2/campaigns/12/offers"
_CATALOG = "/v2/businesses/34/offer-mappings"
_TARIFFS = "/v2/tariffs/calculate"


def _ok(**result):
    return httpx.Response(200, json={"status": "OK", "result": result})


def _rubles(value):
    return {"value": value, "currencyId": "RUR"}


def _placement(sku, price=100, **fields):
    return {"offerId": sku, "basicPrice": _rubles(price), **fields}


def _mapping(sku, **fields):
    return {
        "offer": {
            "offerId": sku,
            "name": f"Name {sku}",
            "marketCategoryId": 10,
            "weightDimensions": {"length": 1, "width": 2, "height": 3, "weight": 4},
            **fields,
        }
    }


def _tariff(kind, amount, currency="RUR"):
    return {"type": kind, "amount": amount, "currency": currency, "parameters": []}


def _unit(**overrides):
    return ForecastInput(
        **(
            {
                "selling_price": D("100"),
                "catalog_cost": D("30"),
                "extra_expenses": D("5"),
                "marketplace_expenses_min": D("10"),
                "marketplace_expenses_max": D("10"),
                "warnings": ["source warning"],
            }
            | overrides
        )
    )


@pytest.fixture
def mock_market(monkeypatch):
    client_class = httpx.AsyncClient

    def install(handler):
        def dispatch(request):
            assert request.method == "POST"
            assert request.url.scheme == "https"
            assert request.url.host == "api.partner.market.yandex.ru"
            assert request.headers["Api-Key"] == "test-key"
            assert request.headers["Content-Type"] == "application/json"
            return handler(request, json.loads(request.content, parse_float=D))

        transport = httpx.MockTransport(dispatch)
        monkeypatch.setattr(
            forecast.httpx,
            "AsyncClient",
            lambda **kwargs: client_class(transport=transport, **kwargs),
        )

    return install


def test_exact_forecast_uses_cost_override_including_zero_and_is_pure():
    inputs = _unit()
    result = calculate_forecast(inputs, D("0"))
    assert result.expected_marketplace_expenses == D("10")
    assert result.expected_marketplace_income == D("90")
    assert result.expected_total_expenses == D("15")
    assert (
        result.expected_total_expenses_min
        == result.expected_total_expenses_max
        == D("15")
    )
    assert (
        result.expected_profit
        == result.expected_profit_min
        == result.expected_profit_max
        == D("85")
    )
    assert result.expected_profit_margin == D("85")
    assert result.warnings == ["source warning"]
    result.warnings.append("changed")
    assert inputs.warnings == ["source warning"]
    with_catalog_cost = calculate_forecast(inputs, None)
    assert with_catalog_cost.expected_total_expenses == D("15")
    assert with_catalog_cost.expected_profit == D("55")


def test_range_reports_expense_and_profit_bounds_without_point_estimates():
    result = calculate_forecast(_unit(marketplace_expenses_max=D("85")), None)
    assert result.expected_profit_min == D("-20")
    assert result.expected_profit_max == D("55")
    assert result.expected_marketplace_expenses is None
    assert result.expected_marketplace_income is None
    assert result.expected_total_expenses is None
    assert result.expected_total_expenses_min == D("15")
    assert result.expected_total_expenses_max == D("90")
    assert result.expected_profit is None
    assert result.expected_profit_margin is None
    assert len(result.warnings) == 2


def test_unknown_external_expenses_are_not_zero_but_explicit_zero_is_valid():
    unknown = calculate_forecast(_unit(extra_expenses=None), None)
    assert unknown.expected_marketplace_income == D("90")
    assert unknown.expected_total_expenses is None
    assert unknown.expected_total_expenses_min is None
    assert unknown.expected_total_expenses_max is None
    assert unknown.expected_profit is None
    assert unknown.expected_profit_min is None
    assert unknown.expected_profit_max is None
    assert any("дополнительные расходы" in warning for warning in unknown.warnings)

    zero = calculate_forecast(_unit(extra_expenses=D(0)), None)
    assert zero.expected_total_expenses == D("10")
    assert zero.expected_profit == D("60")


@pytest.mark.parametrize("upper, exact", [(D("10"), D("15")), (D("85"), None)])
def test_missing_unit_cost_leaves_expenses_known_but_profit_unknown(upper, exact):
    inputs = _unit(catalog_cost=None, marketplace_expenses_max=upper)
    result = calculate_forecast(inputs, None)
    assert result.expected_total_expenses == exact
    assert result.expected_total_expenses_min == D("15")
    assert result.expected_total_expenses_max == upper + D("5")
    assert result.expected_profit is None
    assert result.expected_profit_min is None
    assert result.expected_profit_max is None
    assert result.expected_profit_margin is None
    assert "Неизвестна себестоимость." in result.warnings
    assert inputs.warnings == ["source warning"]


def test_zero_price_has_no_margin():
    result = calculate_forecast(_unit(selling_price=D(0)), None)
    assert result.expected_profit == D("-45")
    assert result.expected_profit_margin is None


def test_invalid_bounds_and_input_defaults():
    result = calculate_forecast(_unit(marketplace_expenses_max=D(0)), None)
    assert result.expected_total_expenses_min is None
    assert result.expected_total_expenses_max is None
    assert result.expected_profit is None
    assert ForecastInput().model_dump(exclude={"warnings"}) == dict.fromkeys(
        [
            "offer_name",
            "selling_price",
            "catalog_cost",
            "extra_expenses",
            "marketplace_expenses_min",
            "marketplace_expenses_max",
        ]
    )
    assert ForecastInput().warnings == []


@pytest.mark.asyncio
async def test_full_campaign_follows_page_token_and_preserves_decimal_money(
    mock_market,
):
    # More digits than a float can round-trip; the request must use a JSON number.
    price = "100.00000000000000000001"
    calls = []

    def handler(request, body):
        path = request.url.path
        calls.append(path)
        if path == _CAMPAIGN:
            assert body == {}
            if "pageToken" not in request.url.params:
                assert dict(request.url.params) == {"limit": "200"}
                return httpx.Response(
                    200,
                    content=(
                        '{"status":"OK","result":{"paging":{"nextPageToken":"another+/="},"offers":'
                        '[{"offerId":"first","basicPrice":{"value":999,"currencyId":"RUR"},'
                        f'"campaignPrice":{{"value":{price},"currencyId":"RUR","discountBase":200}}}}]}}}}'
                    ),
                )
            assert dict(request.url.params) == {
                "limit": "200",
                "pageToken": "another+/=",
            }
            return _ok(offers=[_placement("second", 50)])
        if path == _CATALOG:
            assert not request.url.query
            assert body == {"offerIds": ["first", "second"]}
            first = _mapping(
                "first", purchasePrice=_rubles(20), additionalExpenses=_rubles(0)
            )
            first["mapping"] = {"marketCategoryId": 42}
            return _ok(
                offerMappings=[_mapping("second"), first, _mapping("catalog-only")]
            )
        assert path == _TARIFFS
        assert body == {
            "parameters": {"campaignId": 12, "currency": "RUR"},
            "offers": [
                {
                    "categoryId": 42,
                    "price": D(price),
                    "quantity": 1,
                    "length": 1,
                    "width": 2,
                    "height": 3,
                    "weight": 4,
                },
                {
                    "categoryId": 10,
                    "price": 50,
                    "quantity": 1,
                    "length": 1,
                    "width": 2,
                    "height": 3,
                    "weight": 4,
                },
            ],
        }
        assert f'"price":{price}'.encode() in request.content
        return httpx.Response(
            200,
            content=(
                '{"status":"OK","result":{"offers":[{"tariffs":['
                '{"type":"FEE","amount":0.10000000000000000001,"currency":"RUR"},'
                '{"type":"SORTING","amount":5,"currency":"RUR"},'
                '{"type":"FEE","amount":0.40000000000000000001,"currency":"RUR"},'
                '{"type":"SORTING","amount":2,"currency":"RUR"}'
                ']},{"tariffs":[{"type":"FEE","amount":0,"currency":"RUR"},'
                '{"type":"FEE","amount":0,"currency":"RUR"}]}]}}'
            ),
        )

    mock_market(handler)
    inputs = await fetch_forecasts("test-key", 34, 12)
    assert calls == [_CAMPAIGN, _CAMPAIGN, _CATALOG, _TARIFFS]
    assert set(inputs) == {"first", "second"}
    first, second = inputs["first"], inputs["second"]
    assert first.offer_name == "Name first"
    assert first.selling_price == D(price)
    assert first.catalog_cost == D(20)
    assert first.extra_expenses == D(0)
    assert first.marketplace_expenses_min == D("2.10000000000000000001")
    assert first.marketplace_expenses_max == D("5.40000000000000000001")
    assert any("additionalExpenses" in warning for warning in first.warnings)
    assert any("квант" in warning for warning in first.warnings)
    assert calculate_forecast(first, None).expected_profit_min == D("74.6")
    assert second.selling_price == D(50)
    assert second.extra_expenses is None
    assert second.marketplace_expenses_min == second.marketplace_expenses_max == D(0)


@pytest.mark.asyncio
async def test_addressed_batches_and_missing_campaign_sku(mock_market):
    sizes = {_CAMPAIGN: [], _CATALOG: [], _TARIFFS: []}
    skus = {f"sku-{n:03}" for n in range(201)} | {"missing"}

    def handler(request, body):
        path = request.url.path
        assert not request.url.query
        if path != _TARIFFS:
            assert set(body) == {"offerIds"}
            ids = body["offerIds"]
            assert len(ids) == len(set(ids)) and set(ids) <= skus
            sizes[path].append(len(ids))
            if path == _CAMPAIGN:
                return _ok(offers=[_placement(sku) for sku in ids if sku != "missing"])
            assert path == _CATALOG
            return _ok(offerMappings=[_mapping(sku) for sku in ids])
        sizes[path].append(len(body["offers"]))
        return _ok(
            offers=[
                {"offer": offer, "tariffs": [_tariff("FEE", len(sizes[path]))]}
                for offer in body["offers"]
            ]
        )

    mock_market(handler)
    inputs = await fetch_forecasts("test-key", 34, 12, skus)
    assert sizes == {_CAMPAIGN: [200, 2], _CATALOG: [100, 100, 2], _TARIFFS: [200, 1]}
    assert set(inputs) == skus
    assert inputs["missing"].offer_name == "Name missing"
    assert inputs["missing"].selling_price is None
    assert inputs["missing"].marketplace_expenses_min is None
    assert inputs["missing"].warnings
    assert inputs["sku-199"].marketplace_expenses_min == D(1)
    assert inputs["sku-200"].marketplace_expenses_min == D(2)


@pytest.mark.asyncio
async def test_invalid_tariff_inputs_do_not_call_calculator(mock_market):
    def handler(request, body):
        if request.url.path == _CAMPAIGN:
            return _ok(
                offers=[
                    _placement("bad-currency", campaignPrice=_tariff_price("EUR")),
                    _placement("bad-dimensions"),
                    _placement("bad-category"),
                ]
            )
        assert request.url.path == _CATALOG
        return _ok(
            offerMappings=[
                _mapping("bad-currency", additionalExpenses=_tariff_price("USD")),
                _mapping("bad-dimensions", weightDimensions={"length": 0}),
                _mapping(
                    "bad-category", marketCategoryId=True, purchasePrice=_rubles(-1)
                ),
            ]
        )

    mock_market(handler)
    result = await fetch_forecasts("test-key", 34, 12)
    assert (
        result["bad-currency"].selling_price is None
    )  # No fallback over an invalid override.
    assert result["bad-currency"].extra_expenses is None
    assert result["bad-category"].catalog_cost is None
    assert all(
        item.marketplace_expenses_min is None and item.warnings
        for item in result.values()
    )


def _tariff_price(currency):
    return {"value": 50, "currencyId": currency}


@pytest.mark.parametrize(
    "bad_tariff",
    [
        _tariff("UNRECOGNIZED", 2),
        _tariff("FEE", 2, "USD"),
        _tariff("FEE", -1),
        _tariff("FEE", "1.25"),
        _tariff("FEE", True),
        _tariff("FEE", None),
        {"type": "FEE", "amount": 2},
        None,
    ],
)
@pytest.mark.asyncio
async def test_invalid_tariff_does_not_make_partial_sku_total(mock_market, bad_tariff):
    def handler(request, body):
        if request.url.path == _CAMPAIGN:
            return _ok(offers=[_placement("sku"), _placement("other")])
        if request.url.path == _CATALOG:
            return _ok(offerMappings=[_mapping(sku) for sku in body["offerIds"]])
        assert request.url.path == _TARIFFS
        return _ok(
            offers=[
                {"tariffs": [_tariff("FEE", 5), bad_tariff]},
                {"tariffs": [_tariff("FEE", 6)]},
            ]
        )

    mock_market(handler)
    result = await fetch_forecasts("test-key", 34, 12)
    assert result["sku"].marketplace_expenses_min is None
    assert result["sku"].marketplace_expenses_max is None
    assert result["sku"].warnings
    assert result["other"].marketplace_expenses_min == D(6)


@pytest.mark.parametrize(
    "rows", [[], [{"tariffs": []}], [{"tariffs": [_tariff("FEE", 0)]}]]
)
@pytest.mark.asyncio
async def test_empty_tariffs_or_truncated_response_cannot_be_zero(mock_market, rows):
    skus = ["sku", "other"] if rows and rows[0]["tariffs"] else ["sku"]

    def handler(request, body):
        if request.url.path == _CAMPAIGN:
            return _ok(offers=[_placement(sku) for sku in skus])
        if request.url.path == _CATALOG:
            return _ok(offerMappings=[_mapping(sku) for sku in skus])
        assert request.url.path == _TARIFFS
        return _ok(offers=rows)

    mock_market(handler)
    result = await fetch_forecasts("test-key", 34, 12)
    assert all(
        item.marketplace_expenses_min is None and item.warnings
        for item in result.values()
    )


@pytest.mark.asyncio
async def test_empty_selection_makes_no_http_calls(mock_market):
    mock_market(lambda *_: pytest.fail("unexpected API request"))
    assert await fetch_forecasts("test-key", 34, 12, set()) == {}


@pytest.mark.parametrize(
    ("paging", "message"),
    [
        ({"nextPageToken": "repeat"}, "repeated nextPageToken"),
        ({"nextPageToken": 123}, "invalid.*nextPageToken"),
        ([], "expected result.paging to be an object"),
    ],
)
@pytest.mark.asyncio
async def test_invalid_pagination_does_not_return_partial_assortment(
    mock_market, paging, message
):
    mock_market(lambda *_: _ok(offers=[_placement("sku")], paging=paging))
    with pytest.raises(ValueError, match=message):
        await fetch_forecasts("test-key", 34, 12)


@pytest.mark.asyncio
async def test_http_and_api_errors_do_not_look_like_empty_assortment(mock_market):
    mock_market(lambda *_: httpx.Response(403))
    with pytest.raises(httpx.HTTPStatusError):
        await fetch_forecasts("test-key", 34, 12)
    mock_market(lambda *_: httpx.Response(200, json={"status": "ERROR"}))
    with pytest.raises(ValueError, match="expected an OK response"):
        await fetch_forecasts("test-key", 34, 12)
