from datetime import date, timedelta
from decimal import Decimal as D

from app.fin_report.calculations import allocate, build_rows
from app.fin_report.forecast import ForecastInput, ForecastResult
from app.fin_report.schemas import ImportedReport, Sale, ServiceExpense

START = date(2026, 8, 1)
END = date(2026, 8, 31)
TODAY = date(2026, 9, 15)


def sale(order_id=1, shop_sku="SKU", **updates):
    return Sale.model_validate(
        dict(
            order_id=order_id,
            shop_sku=shop_sku,
            delivery_date=START,
            delivered_quantity=1,
            quantity_events=["delivered"],
            total_accruals=D("1000"),
            total_refunds=D(0),
            other_adjustments=D(0),
        )
        | updates
    )


def expense(amount, **updates):
    return ServiceExpense.model_validate(
        dict(
            amount=D(amount) if amount is not None else None,
            service_date=START,
            in_scope=True,
            allocatable=True,
        )
        | updates
    )


def calculate(
    sales=(),
    expenses=(),
    *,
    purchases=None,
    history=None,
    forecasts=None,
    snapshots=None,
):
    rows, unallocated, warnings = build_rows(
        ImportedReport(sales=list(sales), expenses=list(expenses)),
        START,
        END,
        TODAY,
        purchases or {},
        history or {},
        forecasts or {},
        snapshots or {},
    )
    return {row.shop_sku: row for row in rows}, unallocated, warnings


def test_single_product_and_reconciliation_not_double_counted():
    rows, unallocated, warnings = calculate(
        [sale(reconciliation_income=D(800))],
        [expense(200, shop_sku="SKU", order_id=1)],
        purchases={(1, "SKU"): D(400)},
        snapshots={
            (1, "SKU"): ForecastResult(
                expected_profit=D(380), expected_marketplace_expenses=D(195)
            )
        },
    )
    row = rows["SKU"]
    assert row.sold_quantity == 1 and row.returned_quantity == 0
    assert row.net_marketplace_income == D(800)
    assert row.actual_profit == row.actual_profit_per_unit == D(400)
    assert row.actual_profit_margin == D(40)
    assert row.profit_deviation == D(20) and row.expenses_deviation == D(5)
    assert unallocated == 0 and not warnings


def test_multiple_skus_and_shared_cost_separately():
    rows, _, _ = calculate(
        [
            sale(shop_sku="A", total_accruals=D(750)),
            sale(shop_sku="B", total_accruals=D(250)),
        ],
        [expense(100, order_id=1), expense(80), expense(15, order_id=1, shop_sku="B")],
    )
    assert rows["A"].allocated_order_expenses == D(75)
    assert rows["A"].allocated_general_expenses == D(60)
    assert rows["A"].direct_product_expenses == 0
    assert rows["B"].allocated_order_expenses == D(25)
    assert rows["B"].allocated_general_expenses == D(20)
    assert rows["B"].direct_product_expenses == D(15)


def test_split_deliveries_do_not_assign_full_order_fee_twice():
    rows, _, _ = calculate(
        [sale(shop_sku="A"), sale(shop_sku="B", delivery_date=TODAY)],
        [expense(100, order_id=1)],
    )
    assert set(rows) == {"A"}
    assert rows["A"].allocated_order_expenses == D(50)


def test_multiple_units_partial_return_and_late_correction():
    original = sale(delivered_quantity=3, total_accruals=D(3000))
    fees = [expense(300, order_id=1, shop_sku="SKU")]
    history = {"SKU": [(START, D(300)), (TODAY, D(450))]}
    before, _, _ = calculate([original], fees, history=history)
    returned = original.model_copy(
        update={
            "returned_quantity": 1,
            "returned_date": TODAY,
            "total_refunds": D(1000),
            "other_adjustments": D(-20),
            "quantity_events": ["delivered", "returned"],
        }
    )
    after, _, _ = calculate(
        [returned],
        [*fees, expense(50, order_id=1, shop_sku="SKU", service_date=TODAY)],
        history=history,
    )
    assert before["SKU"].actual_profit == D(1800)
    assert after["SKU"].sold_quantity == 2
    assert after["SKU"].returned_quantity == 1
    assert after["SKU"].cost_price == D(450)
    assert after["SKU"].total_cost_price == D(600)
    assert after["SKU"].actual_profit == D(1030)


def test_full_return_reverses_cogs_but_not_cost_of_services():
    rows, _, _ = calculate(
        [
            sale(
                returned_quantity=1,
                total_refunds=D(1000),
                quantity_events=["delivered", "returned"],
            )
        ],
        [expense(62, order_id=1, shop_sku="SKU")],
    )
    row = rows["SKU"]
    assert row.sold_quantity == 0 and row.returned_quantity == 1
    assert row.total_cost_price == 0 and row.actual_profit == D(-62)
    assert row.actual_profit_per_unit is None and row.actual_profit_margin is None
    assert not row.missing_cost_order_ids


def test_unredeemed_separate_from_returns_and_without_cogs():
    rows, _, _ = calculate(
        [
            sale(
                delivery_date=None,
                delivered_quantity=None,
                unredeemed_date=START,
                unredeemed_quantity=2,
                total_accruals=D(0),
                quantity_events=["unredeemed"],
            )
        ],
        [expense(42, order_id=1, shop_sku="SKU")],
    )
    row = rows["SKU"]
    assert row.unredeemed_quantity == 2
    assert row.returned_quantity == row.sold_quantity == row.total_cost_price == 0
    assert row.actual_profit == D(-42)


def test_missing_cost_can_be_filled_without_changing_current_catalog_price():
    sources = {
        "SKU": ForecastInput(
            catalog_cost=D(650),
            selling_price=D(1000),
            extra_expenses=D(0),
            marketplace_expenses_min=D(100),
            marketplace_expenses_max=D(200),
        )
    }
    first, _, _ = calculate([sale()], forecasts=sources)
    edited, _, _ = calculate(
        [sale()], forecasts=sources, purchases={(1, "SKU"): D(400)}
    )
    assert first["SKU"].actual_profit is None and first[
        "SKU"
    ].missing_cost_order_ids == [1]
    assert edited["SKU"].total_cost_price == D(400) and edited[
        "SKU"
    ].actual_profit == D(600)
    assert (
        edited["SKU"].cost_price == D(650) and not edited["SKU"].missing_cost_order_ids
    )
    assert edited["SKU"].expected_profit is None
    assert (edited["SKU"].expected_profit_min, edited["SKU"].expected_profit_max) == (
        D(150),
        D(250),
    )


def test_zero_override_beats_effective_cost_and_future_values_are_not_applied():
    history = {"SKU": [(START, D(350)), (TODAY, D(500))]}
    rows, _, _ = calculate(
        [sale(1), sale(2, delivery_date=date(2026, 8, 16))],
        history=history,
        purchases={(2, "SKU"): D(0)},
    )
    assert rows["SKU"].total_cost_price == D(350)


def test_period_without_sales_leaves_general_fees_unallocated():
    rows, unallocated, warnings = calculate(
        expenses=[expense(80)], forecasts={"SKU": ForecastInput()}
    )
    assert unallocated == D(80) and warnings
    assert rows["SKU"].sold_quantity == 0 and rows["SKU"].actual_profit_per_unit is None


def test_unknown_amount_or_return_stays_unknown():
    rows, _, _ = calculate(
        [sale(quantity_events=["delivered", "returned"], returned_quantity=None)],
        [expense(-12, order_id=1, shop_sku="SKU")],
    )
    row = rows["SKU"]
    assert row.sold_quantity is None and row.total_expenses is None
    assert row.actual_profit is None


def test_fully_refunded_order_level_fee_is_not_shown_as_zero():
    rows, unallocated, _ = calculate(
        [
            sale(
                returned_quantity=1,
                total_refunds=D(1000),
                quantity_events=["delivered", "returned"],
            )
        ],
        [expense(22, order_id=1)],
    )
    assert unallocated == D(22)
    assert rows["SKU"].total_expenses is None and rows["SKU"].actual_profit is None


def test_split_dates_keep_known_quantities_and_use_separate_historical_costs():
    second = START + timedelta(days=1)
    deliveries = {START: 1, second: 2}
    positions = [
        sale(delivery_date=None, delivered_quantity=3, delivery_quantities=deliveries)
    ]
    rows, _, _ = calculate(
        positions, history={"SKU": [(START, D(300)), (second, D(400))]}
    )
    assert rows["SKU"].sold_quantity == 3
    assert rows["SKU"].total_cost_price == D(1100)


def test_partial_delivery_in_other_period_keeps_known_quantity_but_not_full_money():
    positions = [
        sale(
            delivery_date=None,
            delivered_quantity=3,
            delivery_quantities={START: 1, TODAY: 2},
        )
    ]
    rows, unallocated, _ = calculate(
        positions,
        [expense(100, shop_sku="SKU", order_id=1)],
        purchases={(1, "SKU"): D(200)},
    )
    assert rows["SKU"].sold_quantity == 1 and rows["SKU"].total_cost_price == D(200)
    assert rows["SKU"].total_accruals is None and rows["SKU"].actual_profit is None
    assert unallocated == D(100)


def test_cost_allocation_preserves_total_and_has_no_negative_rounding_artifacts():
    shares = allocate(D("0.02"), {sku: D(1) for sku in "ABCDE"})
    assert shares == {"A": D("0.01"), "B": D("0.01"), "C": D(0), "D": D(0), "E": D(0)}
    assert allocate(D(10), {"A": None, "B": D(3)}) is None
