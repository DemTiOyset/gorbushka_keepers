import { useId, useRef, useState } from "react";
import type { FinanceReportData, FinanceReportRow } from "../api";
import {
    formatDate,
    formatDecimal,
    formatTimestamp,
    money,
} from "./FinanceShared";

type EditPosition = (
    orderId: number,
    sku: string,
    fallbackFocus: HTMLButtonElement | null,
) => void;

export default function FinanceLedger({
    report,
    onEdit,
}: {
    report: FinanceReportData;
    onEdit: EditPosition;
}) {
    const titleId = useId();
    return (
        <section
            className="actions-section market-ledger"
            aria-labelledby={titleId}
        >
            <div className="section-head">
                <div>
                    <h3 className="section-title" id={titleId}>
                        Отчёт по товарам
                    </h3>
                    <p className="market-note">
                        Магазин № {report.campaign_id} ·{" "}
                        {formatDate(report.date_from)} —{" "}
                        {formatDate(report.date_to)}
                    </p>
                </div>
                <p className="market-note">
                    {report.synced_at
                        ? `Синхронизация: ${formatTimestamp(report.synced_at)}`
                        : "Нет даты синхронизации"}
                </p>
            </div>
            <div className="market-ledger-notes">
                {report.synced_at && report.preliminary && (
                    <p className="market-note">
                        <strong>Предварительный отчёт</strong>
                        {report.data_through &&
                            ` · учтены выгрузки до ${formatDate(report.data_through)}`}
                    </p>
                )}
                <p className="market-note">
                    Нераспределённые расходы:{" "}
                    <strong>{money(report.unallocated_expenses)}</strong>. Не
                    отнесены к отдельным SKU.
                </p>
                <p className="market-note">
                    — нет данных. Доход после услуг не равен выплате на счёт.
                </p>
                <Warnings warnings={report.warnings} />
            </div>
            {!!report.rows.length && (
                <div
                    className="table-wrap"
                    role="region"
                    tabIndex={0}
                    aria-labelledby={titleId}
                >
                    <table className="action-table market-table">
                        <thead>
                            <tr>
                                <th scope="col">Товар</th>
                                <th scope="col" className="col-money">
                                    Продано, шт.
                                </th>
                                <th scope="col" className="col-money">
                                    Доход после услуг
                                </th>
                                <th scope="col" className="col-money">
                                    Факт. прибыль
                                </th>
                                <th scope="col" className="col-money">
                                    Расчётная прибыль
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {report.rows.map((row) => (
                                <LedgerRow
                                    key={row.shop_sku}
                                    row={row}
                                    onEdit={onEdit}
                                />
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
        </section>
    );
}

function forecast(row: FinanceReportRow): string {
    if (row.expected_profit !== null) return money(row.expected_profit);
    if (row.expected_profit_min !== null && row.expected_profit_max !== null) {
        return `${money(row.expected_profit_min)} — ${money(row.expected_profit_max)}`;
    }
    if (row.expected_profit_min !== null)
        return `от ${money(row.expected_profit_min)}`;
    if (row.expected_profit_max !== null)
        return `до ${money(row.expected_profit_max)}`;
    return "—";
}

function LedgerRow({
    row,
    onEdit,
}: {
    row: FinanceReportRow;
    onEdit: EditPosition;
}) {
    const [expanded, setExpanded] = useState(false);
    const detailsId = useId();
    const toggle = useRef<HTMLButtonElement>(null);
    const missingIds = [...new Set(row.missing_cost_order_ids)];

    return (
        <>
            <tr>
                <th scope="row">
                    <button
                        type="button"
                        className="market-row-toggle"
                        aria-expanded={expanded}
                        aria-controls={detailsId}
                        ref={toggle}
                        onClick={() => setExpanded(!expanded)}
                    >
                        <span className="market-row-chevron" aria-hidden="true">
                            {expanded ? "▾" : "▸"}
                        </span>
                        <span>
                            {row.offer_name || row.shop_sku}
                            {row.offer_name && (
                                <span className="market-sku">
                                    {row.shop_sku}
                                </span>
                            )}
                            {!!missingIds.length && (
                                <span className="market-row-flag">
                                    Нет себестоимости · заказов:{" "}
                                    {missingIds.length}
                                </span>
                            )}
                            {!missingIds.length && !!row.warnings.length && (
                                <span className="market-row-flag">
                                    Есть замечания
                                </span>
                            )}
                        </span>
                    </button>
                </th>
                <td className="col-money">{row.sold_quantity ?? "—"}</td>
                <td className="col-money">
                    {money(row.net_marketplace_income)}
                </td>
                <td className="col-money">{money(row.actual_profit)}</td>
                <td className="col-money">{forecast(row)}</td>
            </tr>
            <tr id={detailsId} className="market-detail-row" hidden={!expanded}>
                {expanded && (
                    <td colSpan={5}>
                        {!!missingIds.length && (
                            <section
                                className="market-cost-gap"
                                aria-label={`Себестоимость для SKU ${row.shop_sku}`}
                            >
                                <h4>Укажите себестоимость в заказах</h4>
                                <p className="market-note">
                                    Изменения затронут только позицию{" "}
                                    {row.shop_sku} в выбранном заказе.
                                </p>
                                <ul>
                                    {missingIds.map((id) => (
                                        <li key={id}>
                                            <button
                                                type="button"
                                                className="btn-ghost btn-ghost--small"
                                                aria-label={`Заполнить себестоимость: заказ № ${id}, SKU ${row.shop_sku}`}
                                                onClick={() =>
                                                    onEdit(
                                                        id,
                                                        row.shop_sku,
                                                        toggle.current,
                                                    )
                                                }
                                            >
                                                Заказ № {id}
                                            </button>
                                        </li>
                                    ))}
                                </ul>
                            </section>
                        )}
                        <Warnings warnings={row.warnings} />
                        <div className="market-breakdown">
                            <Metrics
                                title="Продажи и начисления"
                                values={[
                                    ["Цена продажи", money(row.selling_price)],
                                    [
                                        "Возвращено, шт.",
                                        row.returned_quantity ?? "—",
                                    ],
                                    [
                                        "Не выкуплено, шт.",
                                        row.unredeemed_quantity ?? "—",
                                    ],
                                    [
                                        "Всего начислено",
                                        money(row.total_accruals),
                                    ],
                                    ["Возвраты", money(row.total_refunds)],
                                    [
                                        "Прочие корректировки",
                                        money(row.other_adjustments),
                                    ],
                                    [
                                        "Начислено с учётом корректировок",
                                        money(row.net_accruals),
                                    ],
                                ]}
                            />
                            <Metrics
                                title="Фактические расходы и прибыль"
                                values={[
                                    [
                                        "Прямые расходы на товар",
                                        money(row.direct_product_expenses),
                                    ],
                                    [
                                        "Распределённые расходы по заказам",
                                        money(row.allocated_order_expenses),
                                    ],
                                    [
                                        "Распределённые общие расходы",
                                        money(row.allocated_general_expenses),
                                    ],
                                    [
                                        "Всего расходов Маркета",
                                        money(row.total_expenses),
                                    ],
                                    [
                                        "Текущая себестоимость за единицу",
                                        money(row.cost_price),
                                    ],
                                    [
                                        "Себестоимость проданных единиц",
                                        money(row.total_cost_price),
                                    ],
                                    [
                                        "Себестоимость утрат",
                                        money(row.inventory_losses),
                                    ],
                                    [
                                        "Прибыль на единицу",
                                        money(row.actual_profit_per_unit),
                                    ],
                                    [
                                        "Рентабельность",
                                        formatDecimal(
                                            row.actual_profit_margin,
                                            "%",
                                        ),
                                    ],
                                ]}
                            />
                            <Metrics
                                title="Прогноз и отклонения"
                                values={[
                                    [
                                        "Расчётные расходы на единицу",
                                        row.expected_total_expenses === null &&
                                        row.expected_total_expenses_min !==
                                            null &&
                                        row.expected_total_expenses_max !== null
                                            ? `${money(row.expected_total_expenses_min)} — ${money(row.expected_total_expenses_max)}`
                                            : money(
                                                  row.expected_total_expenses,
                                              ),
                                    ],
                                    [
                                        "Расчётная прибыль",
                                        money(row.expected_profit),
                                    ],
                                    [
                                        "Нижняя граница прибыли",
                                        money(row.expected_profit_min),
                                    ],
                                    [
                                        "Верхняя граница прибыли",
                                        money(row.expected_profit_max),
                                    ],
                                    [
                                        "Расчётная рентабельность",
                                        formatDecimal(
                                            row.expected_profit_margin,
                                            "%",
                                        ),
                                    ],
                                    [
                                        "Отклонение прибыли",
                                        money(row.profit_deviation),
                                    ],
                                    [
                                        "Отклонение расходов",
                                        money(row.expenses_deviation),
                                    ],
                                ]}
                            />
                        </div>
                    </td>
                )}
            </tr>
        </>
    );
}

function Metrics({
    title,
    values,
}: {
    title: string;
    values: [string, string | number][];
}) {
    return (
        <section className="market-metrics">
            <h4>{title}</h4>
            <dl>
                {values.map(([label, value]) => (
                    <div key={label}>
                        <dt>{label}</dt>
                        <dd>{value}</dd>
                    </div>
                ))}
            </dl>
        </section>
    );
}

function Warnings({ warnings }: { warnings: string[] }) {
    if (!warnings.length) return null;
    return (
        <div className="market-warnings">
            <strong>Замечания к данным</strong>
            <ul>
                {warnings.map((warning, index) => (
                    <li key={index}>{warning}</li>
                ))}
            </ul>
        </div>
    );
}
