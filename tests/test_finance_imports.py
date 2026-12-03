import json
from datetime import date
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest

from app.fin_report.client import MarketFinanceClient, YandexMarketReportError
from app.fin_report.imports import normalize_campaign

BUSINESS = 21
CAMPAIGN = 500
PARTNER = 72
SCOPE = {"BUSINESS_ID": str(BUSINESS), "PARTNER_ID": str(PARTNER)}
ORDERS = "united-orders"
SERVICES = "united-marketplace-services"
REALIZATION = "goods-realization"
TRANSACTIONS = "orders_and_offers_transactions"
MARGIN = "services_and_orders_margin"


def mock_http(monkeypatch, handler):
    async_client = httpx.AsyncClient

    def factory(**kwargs):
        return async_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr("app.fin_report.client.httpx.AsyncClient", factory)
    return MarketFinanceClient("not-a-real-key")


def archive(files):
    stream = BytesIO()
    with ZipFile(stream, "w") as output:
        for name, text in files.items():
            output.writestr(name, text)
    return stream.getvalue()


def api_result(**result):
    return httpx.Response(200, json={"status": "OK", "result": result})


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [ORDERS, SERVICES, REALIZATION])
async def test_generation_is_campaign_scoped_csv(monkeypatch, kind):
    def respond(request):
        assert request.method == "POST"
        assert request.url.host == "api.partner.market.yandex.ru"
        assert request.url.path == f"/v2/reports/{kind}/generate"
        assert list(request.url.params.multi_items()) == [("format", "CSV")]
        assert request.headers["Api-Key"] == "not-a-real-key"
        expected = (
            {"campaignId": CAMPAIGN, "year": 2026, "month": 1}
            if kind == REALIZATION
            else {
                "businessId": BUSINESS,
                "campaignIds": [CAMPAIGN],
                "dateFrom": "2026-01-15",
                "dateTo": "2026-02-02",
            }
        )
        assert json.loads(request.content) == expected
        return api_result(reportId="report-123")

    client = mock_http(monkeypatch, respond)
    assert (
        await client.start_report(
            kind, BUSINESS, CAMPAIGN, date(2026, 1, 15), date(2026, 2, 2)
        )
        == "report-123"
    )
    with pytest.raises(ValueError, match="Unsupported"):
        await client.start_report(
            "united-netting", BUSINESS, CAMPAIGN, date(2026, 1, 15), date(2026, 2, 2)
        )


@pytest.mark.asyncio
async def test_read_zip_preserves_raw_strings_and_never_authenticates_download(
    monkeypatch,
):
    calls = []

    def respond(request):
        calls.append(request.url.host)
        if request.url.host == "api.partner.market.yandex.ru":
            assert request.url.path == "/v2/reports/info/report-123"
            assert request.headers["Api-Key"] == "not-a-real-key"
            return api_result(
                status="DONE", file="https://files.example/report?signature=mock"
            )
        assert "Api-Key" not in request.headers
        assert "Authorization" not in request.headers
        if request.url.host == "files.example":
            return httpx.Response(302, headers={"Location": "https://cdn.example/data"})
        return httpx.Response(
            200,
            content=archive(
                {
                    f"report/{TRANSACTIONS}.csv": '\ufeffORDER_ID;SHOP_SKU;BUYER_PAYMENT_AMOUNT;OFFER_NAME\r\n12;0001;42,50;"Чай; зелёный"\r\n',
                    f"{MARGIN}.csv": "ORDER_ID,INCOME_WITHOUT_SERVICES\n",
                    "extra.csv": "FUTURE_COLUMN\nhello\n",
                }
            ),
        )

    client = mock_http(monkeypatch, respond)
    assert await client.read_report("report-123", ORDERS) == {
        TRANSACTIONS: [
            {
                "ORDER_ID": "12",
                "SHOP_SKU": "0001",
                "BUYER_PAYMENT_AMOUNT": "42,50",
                "OFFER_NAME": "Чай; зелёный",
            }
        ],
        MARGIN: [],
        "extra": [{"FUTURE_COLUMN": "hello"}],
    }
    assert calls == ["api.partner.market.yandex.ru", "files.example", "cdn.example"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result, expected",
    [
        ({"status": "PENDING", "subStatus": "NO_DATA"}, None),
        ({"status": "PROCESSING"}, None),
        ({"status": "DONE", "subStatus": "NO_DATA"}, {}),
        ({"status": "FAILED", "subStatus": "NO_DATA"}, {}),
    ],
)
async def test_only_terminal_no_data_is_an_empty_result(monkeypatch, result, expected):
    def respond(request):
        assert request.url.host == "api.partner.market.yandex.ru"
        return api_result(**result)

    assert (
        await mock_http(monkeypatch, respond).read_report("report-123", ORDERS)
        == expected
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [
        {"status": "FAILED"},
        {"status": "FAILED", "subStatus": "RESOURCE_NOT_FOUND"},
        {"status": "DONE", "subStatus": "TOO_LARGE"},
        {"status": "DONE"},
        {"status": ["malformed"]},
        {"status": "DONE", "file": "http://files.example/unsafe"},
        {"status": "DONE", "file": "https://files.example:not-a-port/report"},
    ],
)
async def test_failed_or_malformed_result_raises(monkeypatch, result):
    def respond(request):
        assert request.url.host == "api.partner.market.yandex.ru"
        return api_result(**result)

    with pytest.raises(YandexMarketReportError):
        await mock_http(monkeypatch, respond).read_report("report-123", ORDERS)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content", [b"not JSON", b"[]", b'{"status":"OK","result":[]}']
)
async def test_read_report_rejects_malformed_api_envelope(monkeypatch, content):
    client = mock_http(
        monkeypatch, lambda request: httpx.Response(200, content=content)
    )
    with pytest.raises(YandexMarketReportError) as error:
        await client.read_report("report-123", ORDERS)
    assert error.value.status_code == 200


@pytest.mark.asyncio
async def test_download_http_error_is_a_domain_exception(monkeypatch):
    def respond(request):
        if request.url.host == "api.partner.market.yandex.ru":
            return api_result(status="DONE", file="https://files.example/report")
        return httpx.Response(403)

    with pytest.raises(YandexMarketReportError) as error:
        await mock_http(monkeypatch, respond).read_report("report-123", ORDERS)
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_download_redirect_cannot_downgrade_to_http(monkeypatch):
    def respond(request):
        assert request.url.scheme == "https"
        if request.url.host == "api.partner.market.yandex.ru":
            return api_result(status="DONE", file="https://files.example/report")
        return httpx.Response(302, headers={"Location": "http://files.example/report"})

    with pytest.raises(YandexMarketReportError, match="HTTPS"):
        await mock_http(monkeypatch, respond).read_report("report-123", ORDERS)


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [420, 429])
async def test_rate_limit_status_is_exposed(monkeypatch, status_code):
    client = mock_http(monkeypatch, lambda request: httpx.Response(status_code))
    with pytest.raises(YandexMarketReportError) as error:
        await client.start_report(
            ORDERS, BUSINESS, CAMPAIGN, date(2026, 1, 1), date(2026, 2, 1)
        )
    assert error.value.status_code == status_code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content",
    [
        b"not a zip",
        archive({"summary.txt": "No CSV"}),
        archive({"delivered.csv": b"ORDER_ID\n\xff\n"}),
        archive({"delivered.csv": 'ORDER_ID\n"unterminated\n'}),
        archive({"delivered.csv": "ORDER_ID,\n"}),
        archive({"delivered.csv": "ORDER_ID,DELIVERED_COUNT\n1\n"}),
        archive({"delivered.csv": "ORDER_ID,ORDER_ID\n1,2\n"}),
        archive({"a/delivered.csv": "ORDER_ID\n", "b/delivered.csv": "ORDER_ID\n"}),
    ],
)
async def test_malformed_archive_is_not_no_data(monkeypatch, content):
    def respond(request):
        if request.url.host == "api.partner.market.yandex.ru":
            return api_result(status="DONE", file="https://files.example/report")
        return httpx.Response(200, content=content)

    with pytest.raises(YandexMarketReportError):
        await mock_http(monkeypatch, respond).read_report("report-123", REALIZATION)


@pytest.mark.asyncio
async def test_documented_duplicate_ancillary_columns_do_not_hide_quantities(
    monkeypatch,
):
    def respond(request):
        if request.url.host == "api.partner.market.yandex.ru":
            return api_result(status="DONE", file="https://files.example/report")
        return httpx.Response(
            200,
            content=archive(
                {
                    "delivered.csv": "ORDER_ID,DELIVERED_COUNT,UPD_STATUS,UPD_STATUS\n1,2,draft,posted\n",
                }
            ),
        )

    assert await mock_http(monkeypatch, respond).read_report(
        "report-123", REALIZATION
    ) == {
        "delivered": [{"ORDER_ID": "1", "DELIVERED_COUNT": "2"}],
    }


def order(order_id="12", sku="sku-1", **fields):
    return {**SCOPE, "ORDER_ID": order_id, "SHOP_SKU": sku, **fields}


def sales_by_key(result):
    return {(row["order_id"], row["shop_sku"]): row for row in result["sales"]}


def test_merges_own_sku_quantities_late_refunds_and_adjustments_without_double_counting():
    jan_orders = {
        TRANSACTIONS: [
            order(
                CREATION_DATE="2026-01-08",
                DELIVERY_DATE="2026-01-11",
                OFFER_NAME="Earlier name",
                BUYER_PAYMENT_AMOUNT="90.10",
                BUYER_PAYMENT_ID="sale-1",
                MARKETPLACE_DISCOUNT_PAYMENT_AMOUNT="10,05",
                NETTING_AMOUNT="70",
                BILLING_PRICE="500",
            ),
            order(
                BUYER_PAYMENT_AMOUNT="18.05",
                BUYER_PAYMENT_ID="sale-2",
                SPASIBO_PAYMENT_AMOUNT="1.10",
            ),
            order(sku="sku-2", BUYER_PAYMENT_AMOUNT="30"),
        ],
        MARGIN: [{**SCOPE, "ORDER_ID": "12", "INCOME_WITHOUT_SERVICES": "999"}],
    }
    feb_orders = {
        TRANSACTIONS: [
            order(
                OFFER_NAME="Updated name",
                BUYER_PAYMENT_AMOUNT="90.10",
                BUYER_PAYMENT_ID="sale-1",
                REFUND_BUYER_PAYMENT_AMOUNT="7.20",
                REFUND_BUYER_PAYMENT_ID="refund-1",
                REFUND_MARKETPLACE_DISCOUNT_PAYMENT_AMOUNT="0.80",
                DEFECT_REFUND_PAYMENT_AMOUNT="2.30",
            ),
            order(sku="sku-2", REFUND_BUYER_PAYMENT_AMOUNT="30"),
        ]
    }
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            ORDERS: [jan_orders, feb_orders],
            REALIZATION: [
                {
                    "delivered": [
                        {
                            "ORDER_ID": "12",
                            "YOUR_SKU": "sku-1",
                            "SHOP_SKU": "not-the-seller-id",
                            "DELIVERED_COUNT": "2",
                            "DELIVERY_DATE": "11.01.2026",
                        },
                        {
                            "ORDER_ID": "12",
                            "SHOP_SKU": "sku-1",
                            "DELIVERED_COUNT": "1",
                            "DELIVERY_DATE": "2026-01-11T12:30:00",
                        },
                        {
                            "ORDER_ID": "12",
                            "YOUR_SKU": "sku-2",
                            "DELIVERED_COUNT": "1",
                            "DELIVERY_DATE": "2026-01-11",
                        },
                    ]
                },
                {
                    "returned": [
                        {
                            "ORDER_ID": "12",
                            "YOUR_SKU": "sku-1",
                            "RETURNED_COUNT": "1",
                            "DELIVERED_COUNT": "3",
                            "DELIVERY_DATE": "2026-01-11",
                            "RETURN_WAREHOUSE_OR_SC_ACCEPT_DATE": "2026-02-04",
                        },
                        {
                            "ORDER_ID": "12",
                            "YOUR_SKU": "sku-2",
                            "RETURNED_COUNT": "1",
                            "DELIVERED_COUNT": "1",
                            "DELIVERY_DATE": "2026-01-11",
                        },
                    ],
                    "lost_items": [
                        {
                            "ORDER_ID": "12",
                            "YOUR_SKU": "sku-1",
                            "TRANSFERRED_TO_DELIVERY_COUNT": "5",
                            "COMPENSATION_AMOUNT": "12.05",
                            "COMPENSATION_DATE": "2026-02-01",
                        },
                    ],
                },
                {
                    "lost_items": [
                        {
                            "ORDER_ID": "12",
                            "YOUR_SKU": "sku-1",
                            "COMPENSATION_AMOUNT": "12.05",
                            "COMPENSATION_DATE": "2026-02-01",
                            "DECOMPENSATION_AMOUNT": "5.75",
                            "DECOMPENSATION_DATE": "2026-03-01",
                        },
                    ]
                },
            ],
        },
    )
    assert result["partner_id"] == PARTNER != CAMPAIGN
    sales = sales_by_key(result)
    assert set(sales) == {(12, "sku-1"), (12, "sku-2")}
    assert sales[12, "sku-1"] == {
        "order_id": 12,
        "shop_sku": "sku-1",
        "offer_name": "Updated name",
        "delivery_date": date(2026, 1, 11),
        "delivery_quantities": {date(2026, 1, 11): 3},
        "returned_date": date(2026, 2, 4),
        "unredeemed_date": None,
        "quantity_events": ["delivered", "lost_items", "returned"],
        "order_date": date(2026, 1, 8),
        "delivered_quantity": 3,
        "returned_quantity": 1,
        "unredeemed_quantity": None,
        "total_accruals": Decimal("119.30"),
        "total_refunds": Decimal("8.00"),
        "other_adjustments": Decimal("4.00"),
        "loss_quantity": None,
        "reconciliation_income": None,
    }
    assert (
        sales[12, "sku-2"]["delivered_quantity"]
        == sales[12, "sku-2"]["returned_quantity"]
        == 1
    )
    assert sales[12, "sku-2"]["total_refunds"] == Decimal("30")
    assert any(
        "repeated identifier across windows" in msg for msg in result["warnings"]
    )
    assert result["order_income"][12] is not None


def test_margin_is_single_sku_reconciliation_only_and_uses_latest_snapshot():
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            ORDERS: [
                {
                    TRANSACTIONS: [order(BUYER_PAYMENT_AMOUNT="52.50")],
                    MARGIN: [
                        {**SCOPE, "ORDER_ID": "12", "INCOME_WITHOUT_SERVICES": "40"}
                    ],
                },
                {
                    MARGIN: [
                        {**SCOPE, "ORDER_ID": "12", "INCOME_WITHOUT_SERVICES": "39.75"}
                    ]
                },
            ]
        },
    )
    sale = result["sales"][0]
    assert sale["total_accruals"] == Decimal("52.50")
    assert sale["reconciliation_income"] == Decimal("39.75")
    assert result["expenses"] == []


def test_canceled_unredeemed_and_unassociated_costs_are_retained_without_inventing_delivery():
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            ORDERS: [
                {
                    TRANSACTIONS: [
                        order(
                            CREATION_DATE="2026-01-03",
                            DELIVERY_DATE="2026-02-01",
                            DELIVERED_OR_RETURNED="0",
                        )
                    ]
                }
            ],
            REALIZATION: [
                {
                    "unredeemed": [
                        {
                            "ORDER_ID": "14",
                            "YOUR_SKU": "0001",
                            "UNREDEEMED_COUNT": "2",
                            "DELIVERY_DATE": "2026-01-12",
                            "UNREDEEMED_WAREHOUSE_OR_SC_ACCEPT_DATE": "15.02.2026 10:30",
                        }
                    ]
                }
            ],
            SERVICES: [
                {
                    "placement": [
                        order(
                            TOTAL_AMOUNT="3.10",
                            TARIFF="99",
                            SERVICE_NAME="Cancellation",
                            SERVICE_DATE_TIME="2026-01-03T22:30:00+03:00",
                            ACT_DATE="2026-02-01",
                        ),
                        order(sku="other-sku", TOTAL_AMOUNT="41"),
                        order(order_id="900", TOTAL_AMOUNT="4.25"),
                        {**order(TOTAL_AMOUNT="90"), "PARTNER_ID": ""},
                        {
                            k: v
                            for k, v in order(TOTAL_AMOUNT="1").items()
                            if k != "BUSINESS_ID"
                        },
                    ],
                    "order_processing": [
                        {
                            **SCOPE,
                            "ORDER_ID": "12",
                            "SERVICE_PRICE": "-1.10",
                            "ORDER_CREATION_DATE_TIME": "2026-01-03T11:00:00",
                        },
                        {
                            **SCOPE,
                            "ORDER_ID": "12",
                            "SERVICE_PRICE": "3.80",
                            "BOX_EXTERNAL_ID": "shipment-12",
                        },
                    ],
                    "paid_storage_after_01-09-26": [
                        {
                            **SCOPE,
                            "SHOP_SKU": "0001",
                            "PAID_STORAGE": "5.15",
                            "TARIFF": "500",
                        }
                    ],
                    "expropriation": [
                        {
                            **SCOPE,
                            "ORDER_NUMBER": "14",
                            "SKU": "0001",
                            "FULL_PRICE": "3.50",
                        }
                    ],
                    "business_subscription": [
                        {"BUSINESS_ID": str(BUSINESS), "SERVICE_PRICE": "60"}
                    ],
                    "shelf": [
                        {
                            "BUSINESS_ID": str(BUSINESS),
                            "CAMPAIGN_ID": str(CAMPAIGN),
                            "SERVICE_PRICE": "99",
                        }
                    ],
                    "sale_commission": [order(SERVICE_PRICE="500")],
                    "future_sheet": [order(SERVICE_PRICE="10")],
                }
            ],
        },
    )
    sales = sales_by_key(result)
    assert sales[12, "sku-1"]["delivery_date"] is None
    assert sales[14, "0001"]["delivery_date"] is None
    assert sales[14, "0001"]["unredeemed_date"] == date(2026, 2, 15)
    assert sales[14, "0001"]["unredeemed_quantity"] == 2
    assert sales[14, "0001"]["delivered_quantity"] is None
    assert sales[14, "0001"]["total_accruals"] is None
    assert result["expenses"][0] == {
        "order_id": 12,
        "shop_sku": "sku-1",
        "amount": Decimal("3.10"),
        "allocatable": True,
        "in_scope": True,
        "service_date": date(2026, 1, 3),
        "name": "Cancellation",
    }
    assert [(row["amount"], row["allocatable"]) for row in result["expenses"]] == [
        (Decimal("3.10"), True),
        (Decimal("41"), False),
        (Decimal("4.25"), False),
        (Decimal("90"), False),
        (Decimal("1"), False),
        (Decimal("-1.10"), True),
        (Decimal("3.80"), False),
        (Decimal("5.15"), True),
        (Decimal("3.50"), True),
        (Decimal("60"), False),
        (Decimal("99"), False),
        (None, True),
    ]
    assert any("future_sheet" in msg for msg in result["warnings"])
    assert any("negative service cost" in msg for msg in result["warnings"])
    assert any("missing or invalid TOTAL_AMOUNT" in msg for msg in result["warnings"])


@pytest.mark.parametrize(
    "scope, column",
    [({"BUSINESS_ID": "99"}, "BUSINESS_ID"), ({"PARTNER_ID": "73"}, "PARTNER_ID")],
)
def test_rejects_mixed_scope_even_across_report_kinds(scope, column):
    with pytest.raises(YandexMarketReportError, match=column):
        normalize_campaign(
            BUSINESS,
            CAMPAIGN,
            {
                ORDERS: [{TRANSACTIONS: [order()]}],
                SERVICES: [
                    {
                        "shelf": [
                            {
                                **SCOPE,
                                **scope,
                                "CAMPAIGN_ID": str(CAMPAIGN),
                                "SERVICE_PRICE": "1",
                            }
                        ]
                    }
                ],
            },
        )


def test_identical_snapshots_and_unknown_signs_do_not_inflate_actuals():
    services = {
        "business_subscription": [{"BUSINESS_ID": str(BUSINESS), "SERVICE_PRICE": "5"}]
    }
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            ORDERS: [
                {
                    TRANSACTIONS: [
                        order(
                            BUYER_PAYMENT_AMOUNT="12",
                            BUYER_PAYMENT_ID="same",
                            REFUND_BUYER_PAYMENT_AMOUNT="5",
                        )
                    ]
                },
                {
                    TRANSACTIONS: [
                        order(
                            BUYER_PAYMENT_AMOUNT="15",
                            BUYER_PAYMENT_ID="same",
                            REFUND_MARKETPLACE_DISCOUNT_PAYMENT_AMOUNT="-2",
                            FUTURE_PAYMENT_AMOUNT="500",
                        )
                    ]
                },
            ],
            SERVICES: [services, services],
        },
    )
    assert len(result["expenses"]) == 1
    assert result["sales"][0]["total_accruals"] is None
    assert result["sales"][0]["total_refunds"] is None
    assert result["sales"][0]["other_adjustments"] is None
    for expected in [
        "duplicate report",
        "conflicting amounts",
        "ambiguous negative",
        "unknown payment",
    ]:
        assert any(expected in msg for msg in result["warnings"])


def test_missing_or_unidentifiable_values_stay_unknown():
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            ORDERS: [
                {
                    TRANSACTIONS: [
                        order(
                            BUYER_PAYMENT_AMOUNT="1.10",
                            SPASIBO_PAYMENT_ID="missing-amount",
                        )
                    ]
                },
                {TRANSACTIONS: [order(BUYER_PAYMENT_AMOUNT="2.10")]},
            ],
            REALIZATION: [
                {
                    "delivered": [
                        {
                            "ORDER_ID": "12",
                            "YOUR_SKU": "sku-1",
                            "DELIVERED_COUNT": "2",
                            "DELIVERY_DATE": "2026-01-10",
                        },
                        {
                            "ORDER_ID": "12",
                            "YOUR_SKU": "sku-1",
                            "DELIVERED_COUNT": "",
                            "DELIVERY_DATE": "2026-01-12",
                        },
                    ]
                }
            ],
        },
    )
    sale = result["sales"][0]
    assert sale["total_accruals"] is None
    assert sale["delivered_quantity"] is None
    assert sale["delivery_date"] is None
    assert any("without identifiers" in msg for msg in result["warnings"])
    assert any("SPASIBO_PAYMENT_AMOUNT" in msg for msg in result["warnings"])


def test_unverified_scope_does_not_establish_partner_mapping():
    report = {"shelf": [{"PARTNER_ID": str(PARTNER), "SERVICE_PRICE": "0"}]}
    result = normalize_campaign(BUSINESS, CAMPAIGN, {SERVICES: [report]})
    assert result["partner_id"] is None
    assert result["expenses"][0]["amount"] == Decimal(0)
    assert result["expenses"][0]["allocatable"] is False
    assert result["expenses"][0]["in_scope"] is False


def test_realization_alone_does_not_invent_partner_or_payments():
    report = {
        "returned": [
            {
                "ORDER_ID": "12",
                "YOUR_SKU": "001",
                "RETURNED_COUNT": "1",
                "DELIVERED_COUNT": "1",
                "DELIVERY_DATE": "2026-01-01",
                "RETURN_WAREHOUSE_OR_SC_ACCEPT_DATE": "02.02.2026 10:30",
            }
        ]
    }
    result = normalize_campaign(BUSINESS, CAMPAIGN, {REALIZATION: [{}, report, report]})
    assert result["partner_id"] is None
    sale = result["sales"][0]
    assert sale["shop_sku"] == "001"
    assert sale["delivery_date"] == date(2026, 1, 1)
    assert sale["returned_date"] == date(2026, 2, 2)
    assert sale["quantity_events"] == ["returned"]
    assert sale["returned_quantity"] == 1
    assert sale["delivered_quantity"] is None
    assert sale["total_refunds"] is None
    assert normalize_campaign(BUSINESS, CAMPAIGN, {REALIZATION: [{}]}) == {
        "partner_id": None,
        "sales": [],
        "expenses": [],
        "order_income": {},
        "warnings": [],
    }


@pytest.mark.parametrize(
    "sheet, amount_column, date_column",
    [
        ("paid_storage_before_31-05-22", "SERVICE_PRICE", "SERVICE_DATE"),
        ("paid_storage_after_01-06-22", "PAID_STORAGE", "SERVICE_DATE"),
        ("shelf", "SERVICE_PRICE", "SERVICE_DATE"),
        ("delivery_via_transit_warehouse", "SERVICE_PRICE", "SERVICE_DATE"),
        ("product_marking", "SERVICE_PRICE", "SERVICE_DATE_TIME"),
        ("order_processing", "SERVICE_PRICE", "SERVICE_DATE"),
        ("expropriation", "FULL_PRICE", "DATE_TIME"),
    ],
)
def test_expense_date_uses_only_the_documented_service_date(
    sheet, amount_column, date_column
):
    # The unlinked order fields let this test focus on the sheet's date mapping.
    row = {
        **SCOPE,
        amount_column: "10",
        date_column: "2026-02-20T14:00:00+03:00",
        "ACT_DATE": "2026-03-01",
    }
    if sheet == "order_processing":
        row["ORDER_ID"] = ""
    if sheet == "expropriation":
        row["ORDER_NUMBER"] = ""
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {SERVICES: [{sheet: [row, {**row, date_column: "invalid"}]}]},
    )
    first, second = result["expenses"]
    assert first["service_date"] == date(2026, 2, 20)
    assert second["service_date"] is None
    assert first["in_scope"] is first["allocatable"] is True
    assert second["allocatable"] is True
    assert any(f"invalid {date_column}" in warning for warning in result["warnings"])


def test_scope_and_order_association_are_independent():
    fee = {**SCOPE, "SERVICE_PRICE": "", "SERVICE_DATE": "2026-01-20"}
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            SERVICES: [
                {
                    "order_processing": [
                        {**fee, "ORDER_ID": ""},
                        {**fee, "ORDER_ID": "bad"},
                        {**fee, "ORDER_ID": "1900"},
                        {**fee, "ORDER_ID": "", "BOX_EXTERNAL_ID": "shipment-9"},
                        {
                            **fee,
                            "ORDER_ID": "",
                            "ORDER_CREATION_DATE_TIME": "2026-01-19",
                        },
                        fee,
                    ],
                    "business_subscription": [fee, {**fee, "PARTNER_ID": ""}],
                }
            ]
        },
    )
    assert [
        (row["order_id"], row["in_scope"], row["allocatable"])
        for row in result["expenses"]
    ] == [
        (None, True, True),  # Deliberately empty order reference.
        (None, True, False),
        (1900, True, False),
        (None, True, False),
        (None, True, False),
        (None, True, False),  # Missing a documented order column.
        (None, True, True),  # No order column documented for this sheet.
        (None, False, False),
    ]
    assert all(row["amount"] is None for row in result["expenses"])


@pytest.mark.parametrize("second_date", ["", "2026-02-02"])
@pytest.mark.parametrize(
    "sheet, count_column, accept_date",
    [
        ("returned", "RETURNED_COUNT", "RETURN_WAREHOUSE_OR_SC_ACCEPT_DATE"),
        ("unredeemed", "UNREDEEMED_COUNT", "UNREDEEMED_WAREHOUSE_OR_SC_ACCEPT_DATE"),
    ],
)
def test_event_dates_stay_unknown_when_windows_disagree_or_have_missing_dates(
    second_date, sheet, count_column, accept_date
):
    item = {"ORDER_ID": "12", "YOUR_SKU": "sku-1", count_column: "1"}
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            REALIZATION: [
                {sheet: [{**item, accept_date: "2026-01-30"}]},
                {sheet: [{**item, accept_date: second_date}]},
            ]
        },
    )
    sale = result["sales"][0]
    assert sale[f"{sheet}_quantity"] == 2
    assert sale[f"{sheet}_date"] is None
    assert sale["quantity_events"] == [sheet]
    assert sale["delivery_date"] is None
    assert sale["delivered_quantity"] is None
    assert any("no single date assigned" in warning for warning in result["warnings"])


def test_quantity_events_distinguish_absent_invalid_and_loss_without_quantity():
    item = {"ORDER_ID": "12", "YOUR_SKU": "sku-1"}
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            ORDERS: [{TRANSACTIONS: [order(), order(order_id="13")]}],
            REALIZATION: [
                {
                    "lost_items": [{**item, "TRANSFERRED_TO_DELIVERY_COUNT": "9"}],
                    "returned": [{**item, "RETURNED_COUNT": "invalid"}],
                    "transferred_to_delivery": [item, {**item, "ORDER_ID": "14"}],
                    "unredeemed": [],
                }
            ],
        },
    )
    sales = sales_by_key(result)
    assert set(sales) == {(12, "sku-1"), (13, "sku-1")}
    sale = sales[12, "sku-1"]
    assert sale["quantity_events"] == [
        "lost_items",
        "returned",
        "transferred_to_delivery",
    ]
    assert (
        sale["returned_quantity"]
        is sale["loss_quantity"]
        is sale["unredeemed_quantity"]
        is None
    )
    assert sales[13, "sku-1"]["quantity_events"] == []
    assert sales[13, "sku-1"]["returned_quantity"] is None


def test_quantities_use_explicit_zero_not_absence_from_confirmed_reports():
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            REALIZATION: [
                {
                    "delivered": [
                        {"ORDER_ID": "12", "YOUR_SKU": "sku-1", "DELIVERED_COUNT": "2"}
                    ],
                    "returned": [
                        {"ORDER_ID": "12", "YOUR_SKU": "sku-1", "RETURNED_COUNT": "0"}
                    ],
                },
                {},  # A confirmed no-data window doesn't prove all events are covered.
            ]
        },
    )
    sale = result["sales"][0]
    assert sale["delivered_quantity"] == 2
    assert sale["returned_quantity"] == 0
    assert sale["unredeemed_quantity"] is None
    assert sale["quantity_events"] == ["delivered", "returned"]


@pytest.mark.parametrize(
    "suffix", ["ID", "HANDLING_TIME", "BANK_ORDER_ID", "BANK_ORDER_DATE"]
)
def test_blank_payment_without_metadata_is_zero_but_missing_or_expected_is_unknown(
    suffix,
):
    no_refunds = {
        f"REFUND_{name}_PAYMENT_AMOUNT": ""
        for name in ("BUYER", "MARKETPLACE_DISCOUNT", "SPASIBO", "YANDEX_PLUS")
    }
    partial = {
        k: v for k, v in no_refunds.items() if k != "REFUND_SPASIBO_PAYMENT_AMOUNT"
    }
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            ORDERS: [
                {
                    TRANSACTIONS: [
                        order(**no_refunds),
                        order(order_id="13", **partial),
                        order(
                            order_id="14",
                            **no_refunds,
                            **{f"REFUND_BUYER_PAYMENT_{suffix}": "recorded"},
                        ),
                        order(order_id="15", REFUND_BUYER_PAYMENT_AMOUNT="0.00"),
                    ]
                }
            ]
        },
    )
    sales = sales_by_key(result)
    assert sales[12, "sku-1"]["total_refunds"] == Decimal(0)
    assert sales[13, "sku-1"]["total_refunds"] is None
    assert sales[14, "sku-1"]["total_refunds"] is None
    assert sales[15, "sku-1"]["total_refunds"] == Decimal(0)
    assert any(
        "missing or invalid REFUND_BUYER_PAYMENT_AMOUNT" in msg
        for msg in result["warnings"]
    )


def test_blank_no_operation_neither_hides_missing_columns_nor_blocks_late_refund():
    no_refunds = {
        f"REFUND_{name}_PAYMENT_AMOUNT": ""
        for name in ("BUYER", "MARKETPLACE_DISCOUNT", "SPASIBO", "YANDEX_PLUS")
    }
    result = normalize_campaign(
        BUSINESS,
        CAMPAIGN,
        {
            ORDERS: [
                {
                    TRANSACTIONS: [
                        order(**no_refunds),
                        order(order_id="13", **no_refunds),
                    ]
                },
                {
                    TRANSACTIONS: [
                        order(REFUND_BUYER_PAYMENT_AMOUNT="3.10"),
                        order(order_id="13", OFFER_NAME="Updated"),
                    ]
                },
            ]
        },
    )
    sales = sales_by_key(result)
    assert sales[12, "sku-1"]["total_refunds"] == Decimal("3.10")
    assert sales[13, "sku-1"]["total_refunds"] is None
    assert not any("without identifiers" in msg for msg in result["warnings"])
