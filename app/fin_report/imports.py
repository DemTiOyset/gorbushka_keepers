"""Normalize documented Partner API CSV sheets for one authorized campaign."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple

from app.fin_report.client import REPORT_KINDS, YandexMarketReportError

Row = dict[str, str]
SaleKey = tuple[int, str]
Warnings = dict[str, None]

_TRANSACTIONS = "orders_and_offers_transactions"
_MARGIN = "services_and_orders_margin"
_DECOUPLING = "services_with_decoupling"
_PAYMENT_TYPES = ("BUYER", "MARKETPLACE_DISCOUNT", "SPASIBO", "YANDEX_PLUS")
_PAYMENT_GROUPS = {
    "total_accruals": _PAYMENT_TYPES,
    "total_refunds": tuple(f"REFUND_{name}" for name in _PAYMENT_TYPES),
    "other_adjustments": ("DEFECT_REFUND",),
}
_PAYMENT_COLUMNS = {
    f"{name}_PAYMENT_AMOUNT" for names in _PAYMENT_GROUPS.values() for name in names
}
_QUANTITIES = {
    "delivered": ("DELIVERED_COUNT", "delivered_quantity"),
    "returned": ("RETURNED_COUNT", "returned_quantity"),
    "unredeemed": ("UNREDEEMED_COUNT", "unredeemed_quantity"),
}
_REALIZATION_EVENT_DATES = {
    "returned": "RETURN_WAREHOUSE_OR_SC_ACCEPT_DATE",
    "unredeemed": "UNREDEEMED_WAREHOUSE_OR_SC_ACCEPT_DATE",
}
_TRANSFER = "transferred_to_delivery"


class ServiceFields(NamedTuple):
    amount: str = "SERVICE_PRICE"
    order: str = ""
    sku: str = ""
    creation: str = ""
    name: str = "SERVICE_NAME"
    service_date: str = "SERVICE_DATE_TIME"
    related_ref: str = ""


# csv columns from generateUnitedMarketplaceServicesReport.md, not guessed
# aliases. A blank column mapping means that the sheet lacks that association.
_ORDER_AND_SKU = ServiceFields(
    order="ORDER_ID", sku="SHOP_SKU", creation="ORDER_CREATION_DATE_TIME"
)
_SERVICE_FIELDS = {
    **{
        sheet: _ORDER_AND_SKU
        for sheet in (
            "warehouse_processing",
            "delivery",
            "express_delivery",
            "money_withdraw",
        )
    },
    **{
        sheet: _ORDER_AND_SKU._replace(name="")
        for sheet in ("payment_accepting", "payment_transfer")
    },
    **{
        sheet: _ORDER_AND_SKU._replace(amount="TOTAL_AMOUNT")
        for sheet in (
            "placement",
            "sale_commission",
            "item_booking",
        )
    },
    **{
        sheet: _ORDER_AND_SKU._replace(creation="")
        for sheet in (
            "loyalty_and_reviews",
            "installment_plan",
        )
    },
    "crossregional_delivery": _ORDER_AND_SKU._replace(
        creation="",
        related_ref="ORDER_CREATION_DATE_TIME",
    ),
    "boost": _ORDER_AND_SKU._replace(creation="", service_date="SERVICE_DATE"),
    **{
        sheet: ServiceFields(order="ORDER_ID", creation="ORDER_CREATION_DATE_TIME")
        for sheet in ("delivery_from_abroad", "intake_logistics")
    },
    **{
        sheet: ServiceFields(
            order="ORDER_ID",
            creation="ORDER_CREATION_DATE_TIME",
            service_date="SERVICE_DATE",
            related_ref="BOX_EXTERNAL_ID",
        )
        for sheet in ("order_processing", "order_processing_on_warehouse")
    },
    "agency_commission_3pl": ServiceFields(order="ORDER_ID"),
    "storage_of_returns": ServiceFields(
        order="ORDER_ID",
        name="",
        service_date="SERVICE_DATE",
        related_ref="RETURN_ID",
    ),
    **{
        sheet: ServiceFields(sku="SHOP_SKU", name="")
        for sheet in (
            "goods_acceptance",
            "reception_of_surplus",
        )
    },
    "paid_storage_before_31-05-22": ServiceFields(
        sku="SHOP_SKU",
        name="",
        service_date="SERVICE_DATE",
    ),
    "export_from_warehouse": ServiceFields(sku="SHOP_SKU"),
    "utilization": ServiceFields(sku="SHOP_SKU"),
    **{
        sheet: ServiceFields(
            amount="PAID_STORAGE", sku="SHOP_SKU", name="", service_date="SERVICE_DATE"
        )
        for sheet in (
            "paid_storage_after_01-06-22",
            "paid_storage_after_01-09-26",
        )
    },
    **{
        sheet: ServiceFields(service_date="SERVICE_DATE")
        for sheet in (
            "shelf",
            "cpm-boost",
            "product-banners",
            "banners",
            "pushes",
            "popups",
            "mailing",
            "web",
            "tv",
            "yandex-market",
            "pads",
            "extended_service_access",
            "business_subscription",
            "personal_manager",
            "delivery_via_transit_warehouse",
        )
    },
    "product_marking": ServiceFields(),
    "expropriation": ServiceFields(
        "FULL_PRICE",
        "ORDER_NUMBER",
        "SKU",
        name="SERVICE",
        service_date="DATE_TIME",
    ),
}
_KNOWN_SHEETS = {
    "united-orders": {_TRANSACTIONS, _MARGIN, _DECOUPLING},
    "goods-realization": {*_QUANTITIES, _TRANSFER, "lost_items"},
    "united-marketplace-services": set(_SERVICE_FIELDS),
}


def finance_columns(archive: dict[str, list[Row]]) -> dict[str, list[Row]]:
    """Keep only accounting columns in resumable jobs, not buyer or document details."""
    scope = {"BUSINESS_ID", "PARTNER_ID"}
    result = {}
    for sheet, rows in archive.items():
        if sheet == _TRANSACTIONS:
            keys = scope | {
                "ORDER_ID",
                "SHOP_SKU",
                "OFFER_NAME",
                "CREATION_DATE",
                "DELIVERY_DATE",
            }
            keys.update(
                f"{name}_PAYMENT_{field}"
                for names in _PAYMENT_GROUPS.values()
                for name in names
                for field in (
                    "AMOUNT",
                    "ID",
                    "HANDLING_TIME",
                    "BANK_ORDER_ID",
                    "BANK_ORDER_DATE",
                )
            )
        elif sheet in (_MARGIN, _DECOUPLING):
            keys = scope | {"ORDER_ID", "INCOME_WITHOUT_SERVICES"}
        elif sheet in _SERVICE_FIELDS:
            keys = scope | set(_SERVICE_FIELDS[sheet])
        elif sheet in _KNOWN_SHEETS["goods-realization"]:
            keys = {
                "ORDER_ID",
                "OFFER_NAME",
                "SHOP_SKU",
                "YOUR_SKU",
                "ORDER_CREATION_DATE",
                "DELIVERY_DATE",
                "COMPENSATION_AMOUNT",
                "COMPENSATION_DATE",
                "DECOMPENSATION_AMOUNT",
                "DECOMPENSATION_DATE",
            }
            if sheet in _QUANTITIES:
                keys.add(_QUANTITIES[sheet][0])
                if event_date := _REALIZATION_EVENT_DATES.get(sheet):
                    keys.add(event_date)
        else:
            result[sheet] = []
            continue
        result[sheet] = [
            {
                key: value
                for key, value in row.items()
                if key in keys
                or (sheet == _TRANSACTIONS and key.endswith("_PAYMENT_AMOUNT"))
            }
            for row in rows
        ]
    return result


@dataclass
class _Sale:
    offer_name: str | None = None
    order_dates: set[date] = field(default_factory=set)
    order_report_delivery_dates: set[date] = field(default_factory=set)
    realization_delivery_dates: set[date] = field(default_factory=set)
    event_dates: dict[str, set[date | None]] = field(
        default_factory=lambda: defaultdict(set)
    )
    realization_sheets: set[str] = field(default_factory=set)
    quantities: dict[str, int | None] = field(default_factory=dict)
    delivery_quantities: dict[date, int | None] = field(default_factory=dict)
    money: dict[str, list[Decimal | None]] = field(
        default_factory=lambda: defaultdict(list)
    )
    blank_money: dict[str, bool] = field(default_factory=dict)


def normalize_campaign(
    business_id: int,
    campaign_id: int,
    reports: dict[str, list[dict[str, list[dict[str, str]]]]],
) -> dict:
    """Merge disjoint windows in pickup order. This does not filter a cohort or persist it.

    Realization has no business/partner columns: only use archives requested for
    this authorized campaign. Other sheets are checked against the business
    and each other; the campaign number never substitutes for the partner ID.
    Refunds are nonnegative deductions; adjustments are signed deltas.
    Quantities are zero only when explicitly reported. Use quantity_events to
    distinguish an absent row from a present row with an unknown quantity; the
    caller must establish report coverage before interpreting an absence. A payment with
    an explicit blank amount and no transaction metadata marks no operation for
    that component, not evidence about missing columns or report windows.
    Expenses can be attributable to an order or to the scoped shop without an
    order. Allocation eligibility is independent of amount/date availability.
    """
    if business_id <= 0 or campaign_id <= 0:
        raise ValueError("business_id and campaign_id must be positive")

    warnings: Warnings = {}
    sheets, partner_id = _scoped_rows(business_id, campaign_id, reports, warnings)
    sales: dict[SaleKey, _Sale] = defaultdict(_Sale)
    # Per SKU and financial component: window -> payment ID -> row subtotal.
    amounts: dict[
        tuple[SaleKey, str, str], dict[int, dict[str | None, Decimal | None]]
    ] = defaultdict(dict)
    margin: dict[int, dict[int, set[Decimal | None]]] = defaultdict(dict)

    for sheet, rows in sheets["goods-realization"].items():
        if sheet == _TRANSFER:
            continue  # Transfer alone proves neither delivery nor loss.
        for window, row in rows:
            key = _sale_key(row, sheet, warnings, realization=True)
            if key is None:
                continue
            sale = sales[key]
            _set_metadata(sale, row, sheet, warnings, realization=True)
            sale.realization_sheets.add(sheet)
            if sheet in _QUANTITIES:
                column, output = _QUANTITIES[sheet]
                qty = _integer(_cell(row, column))
                if qty is None:
                    warnings[f"{sheet}: missing or invalid {column}"] = None
                sale.quantities[output] = _add(sale.quantities.get(output, 0), qty)
                if sheet == "delivered" and (
                    day := _date(row, "DELIVERY_DATE", sheet, warnings)
                ):
                    sale.delivery_quantities[day] = _add(
                        sale.delivery_quantities.get(day, 0), qty
                    )
                if qty != 0 and (date_column := _REALIZATION_EVENT_DATES.get(sheet)):
                    sale.event_dates[sheet].add(
                        _date(row, date_column, sheet, warnings)
                    )
            else:
                warnings[
                    "lost_items: transferred quantity does not establish loss quantity"
                ] = None
                all_blank = True
                for column, date_column, direction in (
                    ("COMPENSATION_AMOUNT", "COMPENSATION_DATE", 1),
                    ("DECOMPENSATION_AMOUNT", "DECOMPENSATION_DATE", -1),
                ):
                    event_date = _date(row, date_column, sheet, warnings)
                    all_blank &= _record_amount(
                        amounts,
                        key,
                        "other_adjustments",
                        sheet,
                        row,
                        column,
                        window,
                        event_date.isoformat() if event_date else None,
                        warnings,
                        direction=direction,
                        expected=_cell(row, date_column) is not None,
                    )
                sale.blank_money["other_adjustments"] = (
                    sale.blank_money.get("other_adjustments", True) and all_blank
                )

    orders = sheets["united-orders"]
    for sheet, rows in orders.items():
        for window, row in rows:
            if not _has_scope(row):
                warnings[
                    f"{sheet}: skipped row without both business and partner IDs"
                ] = None
                continue
            if sheet == _DECOUPLING:
                warnings[
                    f"{sheet}: not included in actuals; no independent payment established"
                ] = None
                continue
            if sheet == _MARGIN:
                order_id = _integer(_cell(row, "ORDER_ID"), positive=True)
                if order_id is None:
                    warnings[f"{sheet}: missing or invalid ORDER_ID"] = None
                    continue
                amount = _decimal(
                    row, "INCOME_WITHOUT_SERVICES", sheet, warnings, required=True
                )
                margin[order_id].setdefault(window, set()).add(amount)
                continue

            key = _sale_key(row, sheet, warnings)
            if key is None:
                continue
            sale = sales[key]
            _set_metadata(sale, row, sheet, warnings)
            for column in row.keys() - _PAYMENT_COLUMNS:
                if column.endswith("_PAYMENT_AMOUNT"):
                    warnings[
                        f"{sheet}: unknown payment amount column {column}; ignored"
                    ] = None
            for group, names in _PAYMENT_GROUPS.items():
                all_blank = True
                for name in names:
                    prefix = f"{name}_PAYMENT"
                    payment_id = _cell(row, f"{prefix}_ID")
                    all_blank &= _record_amount(
                        amounts,
                        key,
                        group,
                        sheet,
                        row,
                        f"{prefix}_AMOUNT",
                        window,
                        payment_id,
                        warnings,
                        direction=-1 if name == "DEFECT_REFUND" else 1,
                        expected=bool(
                            payment_id
                            or _cell(row, f"{prefix}_HANDLING_TIME")
                            or _cell(row, f"{prefix}_BANK_ORDER_ID")
                            or _cell(row, f"{prefix}_BANK_ORDER_DATE")
                        ),
                    )
                sale.blank_money[group] = (
                    sale.blank_money.get(group, True) and all_blank
                )

    for (key, group, column), windows in amounts.items():
        sales[key].money[group].append(_merge_amount(windows, column, warnings))

    # Report transfer evidence for known sales without creating transfer-only sales.
    for _, row in sheets["goods-realization"].get(_TRANSFER, []):
        key = _sale_key(row, _TRANSFER, warnings, realization=True)
        if key in sales:
            sales[key].realization_sheets.add(_TRANSFER)

    by_order: dict[int, list[dict]] = defaultdict(list)
    normalized_sales = []
    for key, sale in sales.items():
        row = _sale_row(key, sale, warnings)
        normalized_sales.append(row)
        by_order[key[0]].append(row)

    order_income = {}
    for order_id, windows in margin.items():
        latest = windows[max(windows)]
        order_sales = by_order.get(order_id, [])
        if len(latest) != 1:
            warnings[f"{_MARGIN}: conflicting income in one report window"] = None
        else:
            income = next(iter(latest))
            order_income[order_id] = income
            if len(order_sales) == 1:
                order_sales[0]["reconciliation_income"] = income
        if any(values != latest for values in windows.values()):
            warnings[
                f"{_MARGIN}: changed income is a snapshot, not an additional payment"
            ] = None

    expenses = _expenses(sheets["united-marketplace-services"], by_order, warnings)
    return {
        "partner_id": partner_id,
        "sales": normalized_sales,
        "expenses": expenses,
        "order_income": order_income,
        "warnings": list(warnings),
    }


def _scoped_rows(business_id, campaign_id, reports, warnings):
    grouped = {kind: defaultdict(list) for kind in _KNOWN_SHEETS}
    partner_id = observed_partner = None
    for kind, windows in reports.items():
        if kind not in REPORT_KINDS:
            warnings[f"Unknown report kind {kind}; ignored"] = None
            continue
        seen = []
        for window, report in enumerate(windows):
            if report and not (_KNOWN_SHEETS[kind] & report.keys()):
                raise YandexMarketReportError(f"{kind}: no documented report sheets")
            if any(report.values()):
                if report in seen:
                    warnings[
                        f"{kind}: duplicate report contents; repeated snapshot ignored"
                    ] = None
                    continue
                seen.append(report)
            for sheet, rows in report.items():
                if sheet not in _KNOWN_SHEETS[kind]:
                    warnings[f"{kind}: unknown sheet {sheet}; ignored"] = None
                    continue
                for row in rows:
                    if kind != "goods-realization":
                        business = _cell(row, "BUSINESS_ID")
                        partner = _cell(row, "PARTNER_ID")
                        if (
                            business is not None
                            and _integer(business, positive=True) != business_id
                        ):
                            raise YandexMarketReportError(
                                f"{sheet}: unexpected BUSINESS_ID for campaign {campaign_id}"
                            )
                        if partner is not None:
                            parsed = _integer(partner, positive=True)
                            if parsed is None or (
                                observed_partner is not None
                                and observed_partner != parsed
                            ):
                                raise YandexMarketReportError(
                                    f"{sheet}: invalid or mixed PARTNER_IDs for campaign {campaign_id}"
                                )
                            observed_partner = parsed
                            if business is not None:
                                partner_id = parsed
                    grouped[kind][sheet].append((window, row))
    return grouped, partner_id


def _has_scope(row: Row) -> bool:
    return bool(_cell(row, "BUSINESS_ID") and _cell(row, "PARTNER_ID"))


def _cell(row: Row, column: str) -> str | None:
    value = row.get(column, "").strip()
    return value or None


def _sku(row: Row, column: str) -> str | None:
    return row[column] if _cell(row, column) else None


def _integer(value: str | None, *, positive: bool = False) -> int | None:
    if value is None or not re.fullmatch(r"[0-9]{1,19}", value):
        return None
    result = int(value)
    return result if result or not positive else None


def _decimal(
    row: Row, column: str, sheet: str, warnings: Warnings, *, required: bool = False
) -> Decimal | None:
    value = _cell(row, column)
    if value is not None and re.fullmatch(r"[+-]?[0-9]+(?:[.,][0-9]+)?", value):
        return Decimal(value.replace(",", "."))
    if required or value is not None:
        warnings[f"{sheet}: missing or invalid {column}"] = None
    return None


def _date(row: Row, column: str, sheet: str, warnings: Warnings) -> date | None:
    value = _cell(row, column)
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        pass
    for fmt in ("%d.%m.%Y", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    warnings[f"{sheet}: invalid {column}"] = None
    return None


def _sale_key(row, sheet, warnings, *, realization=False) -> SaleKey | None:
    order_id = _integer(_cell(row, "ORDER_ID"), positive=True)
    shop_sku = _sku(row, "SHOP_SKU")
    if realization and (your_sku := _sku(row, "YOUR_SKU")) is not None:
        if shop_sku is not None and shop_sku != your_sku:
            warnings[
                f"{sheet}: YOUR_SKU differs from SHOP_SKU; used the documented seller SKU YOUR_SKU"
            ] = None
        shop_sku = your_sku
    if order_id is None or shop_sku is None:
        warnings[f"{sheet}: skipped row without a valid order and seller SKU"] = None
        return None
    return order_id, shop_sku


def _set_metadata(sale, row, sheet, warnings, *, realization=False):
    if name := _cell(row, "OFFER_NAME"):
        sale.offer_name = name
    if order_date := _date(
        row, "ORDER_CREATION_DATE" if realization else "CREATION_DATE", sheet, warnings
    ):
        sale.order_dates.add(order_date)
    if realization and sheet in {"delivered", "returned"}:
        if delivery_date := _date(row, "DELIVERY_DATE", sheet, warnings):
            sale.realization_delivery_dates.add(delivery_date)
    elif not realization and _integer(_cell(row, "DELIVERED_OR_RETURNED")) != 0:
        if delivery_date := _date(row, "DELIVERY_DATE", sheet, warnings):
            sale.order_report_delivery_dates.add(delivery_date)


def _add(left, right):
    return None if left is None or right is None else left + right


def _record_amount(
    amounts,
    key,
    group,
    sheet,
    row,
    column,
    window,
    event_id,
    warnings,
    *,
    direction,
    expected,
) -> bool:
    if not expected and _cell(row, column) is None:
        # Do not put no-op markers in the payment ledger or use them as IDs.
        return column in row
    amount = _decimal(row, column, sheet, warnings, required=True)
    if amount is not None and amount < 0:
        warnings[f"{sheet}: ambiguous negative {column}; total left unknown"] = None
        amount = None
    if amount is not None and direction == -1:
        amount = amount.copy_negate()
    values = amounts[key, group, column].setdefault(window, {})
    if event_id is not None and event_id in values:
        warnings[
            f"{sheet}: repeated {column} identifier within a window; item amounts aggregated"
        ] = None
    values[event_id] = _add(values.get(event_id, Decimal(0)), amount)
    return False


def _merge_amount(windows, column, warnings) -> Decimal | None:
    if any(value is None for values in windows.values() for value in values.values()):
        return None
    nonzero_windows = [values for values in windows.values() if any(values.values())]
    if len(nonzero_windows) > 1 and any(values.get(None) for values in nonzero_windows):
        warnings[
            f"{column}: cannot distinguish repeated payments across windows without identifiers"
        ] = None
        return None
    known = {}
    unidentified = Decimal(0)
    for values in windows.values():
        for identity, value in values.items():
            if identity is None:
                unidentified += value
            elif identity in known:
                if value != known[identity]:
                    warnings[
                        f"{column}: conflicting amounts for a repeated identifier across windows"
                    ] = None
                    return None
                warnings[
                    f"{column}: repeated identifier across windows counted once"
                ] = None
            else:
                known[identity] = value
    return sum(known.values(), unidentified)


def _single_date(dates, name, warnings) -> date | None:
    if len(dates) > 1:
        warnings[
            f"Conflicting {name} dates for an order/SKU; no single date assigned"
        ] = None
    return next(iter(dates)) if len(dates) == 1 else None


def _event_date(dates: set[date | None], name: str, warnings: Warnings) -> date | None:
    value = _single_date(dates - {None}, name, warnings)
    if None in dates and value is not None:
        warnings[
            f"{name.capitalize()} dates are missing for part of an order/SKU; no single date assigned"
        ] = None
        return None
    return value


def _sale_row(key, sale, warnings):
    delivered_dates = sale.realization_delivery_dates
    if delivered_dates:
        if sale.order_report_delivery_dates - delivered_dates:
            warnings[
                "Order report delivery dates differ from realization; used realization"
            ] = None
    else:
        outcome_sheets = sale.realization_sheets - {_TRANSFER}
        if not outcome_sheets or outcome_sheets & {"delivered", "returned"}:
            delivered_dates = sale.order_report_delivery_dates
    result = {
        "order_id": key[0],
        "shop_sku": key[1],
        "offer_name": sale.offer_name,
        "delivery_date": _single_date(delivered_dates, "delivery", warnings),
        "delivery_quantities": sale.delivery_quantities,
        "returned_date": _event_date(
            sale.event_dates.get("returned", set()), "returned", warnings
        ),
        "unredeemed_date": _event_date(
            sale.event_dates.get("unredeemed", set()), "unredeemed", warnings
        ),
        "quantity_events": sorted(sale.realization_sheets),
        "order_date": _single_date(sale.order_dates, "creation", warnings),
        "loss_quantity": None,
        "reconciliation_income": None,
    }
    result.update({name: sale.quantities.get(name) for _, name in _QUANTITIES.values()})
    for group in _PAYMENT_GROUPS:
        values = sale.money.get(group)
        if values:
            result[group] = (
                sum(values, Decimal(0))
                if all(value is not None for value in values)
                else None
            )
        else:
            result[group] = Decimal(0) if sale.blank_money.get(group) else None
    return result


def _expenses(sheets, by_order, warnings) -> list[dict]:
    expenses = []
    for sheet, rows in sheets.items():
        fields = _SERVICE_FIELDS[sheet]
        for _, row in rows:
            in_scope = _has_scope(row)
            order_ref = _cell(row, fields.order)
            order_id = _integer(order_ref, positive=True)
            shop_sku = _sku(row, fields.sku)
            amount = _decimal(row, fields.amount, sheet, warnings, required=True)
            if amount is not None and amount < 0:
                warnings[
                    f"{sheet}: negative service cost retained as reported; verify correction sign"
                ] = None
            candidates = by_order.get(order_id, [])
            if shop_sku is not None:
                candidates = [
                    sale for sale in candidates if sale["shop_sku"] == shop_sku
                ]
            created = _date(row, fields.creation, sheet, warnings)
            creation_matches = created is not None and any(
                sale["order_date"] == created for sale in candidates
            )
            creation_conflicts = (
                _cell(row, fields.creation) is not None and not creation_matches
            )
            order_link_verified = bool(
                candidates
                and not creation_conflicts
                and (shop_sku is not None or creation_matches)
            )
            # Missing an expected column is schema drift, not a shop-level fee.
            missing_order_column = bool(fields.order and fields.order not in row)
            order_link_absent = (
                order_ref is None
                and not missing_order_column
                and _cell(row, fields.creation) is None
                and _cell(row, fields.related_ref) is None
            )
            allocatable = in_scope and (order_link_verified or order_link_absent)
            if not in_scope:
                warnings[
                    f"{sheet}: service without both business and partner IDs is unallocated"
                ] = None
            elif missing_order_column or (order_ref is not None and order_id is None):
                warnings[
                    f"{sheet}: missing or invalid {fields.order}; service is unallocated"
                ] = None
            elif not allocatable:
                warnings[
                    f"{sheet}: service order or shipment association not verified"
                ] = None
            expenses.append(
                {
                    "order_id": order_id,
                    "shop_sku": shop_sku,
                    "amount": amount,
                    "allocatable": allocatable,
                    "in_scope": in_scope,
                    "service_date": _date(row, fields.service_date, sheet, warnings),
                    "name": _cell(row, fields.name) or sheet,
                }
            )
    return expenses
