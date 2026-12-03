import { useCallback, useId, useMemo, useState, type FormEvent } from "react";
import { api, type FinanceStore, type PurchaseItem } from "../api";
import {
    formatTimestamp,
    LoadError,
    MarketPage,
    money,
    StoreField,
    useFinanceData,
} from "./FinanceShared";
import PurchaseItemDialog from "./PurchaseItemDialog";

export default function Purchases() {
    return (
        <MarketPage
            title="Закупки · Яндекс Маркет"
            subtitle="Укажите поставщика и себестоимость единицы для каждой позиции заказа."
        >
            {(stores) => <PurchaseWorkspace stores={stores} />}
        </MarketPage>
    );
}

function PurchaseWorkspace({ stores }: { stores: FinanceStore[] }) {
    const [campaignId, setCampaignId] = useState(stores[0].campaign_id);
    return (
        <>
            <div className="actions-section market-toolbar">
                <StoreField
                    stores={stores}
                    value={campaignId}
                    onChange={setCampaignId}
                />
            </div>
            <OrderLookup key={campaignId} campaignId={campaignId} />
        </>
    );
}

function OrderLookup({ campaignId }: { campaignId: number }) {
    const [search, setSearch] = useState("");
    const [orderId, setOrderId] = useState<number | null>(null);
    const [searchError, setSearchError] = useState<string | null>(null);
    const [editing, setEditing] = useState<PurchaseItem | null>(null);
    const [savedSku, setSavedSku] = useState<string | null>(null);
    const searchErrorId = useId();

    const loadList = useCallback(
        (signal: AbortSignal) => api.getPurchaseOrders(campaignId, signal),
        [campaignId],
    );
    const loadOrder = useMemo(
        () =>
            orderId === null
                ? null
                : (signal: AbortSignal) =>
                      api.getPurchaseOrder(campaignId, orderId, signal),
        [campaignId, orderId],
    );
    const list = useFinanceData(
        loadList,
        "Не удалось загрузить список заказов",
    );
    const order = useFinanceData(
        loadOrder,
        `Не удалось открыть заказ № ${orderId}`,
    );

    function openOrder(id: number) {
        setSearchError(null);
        setSavedSku(null);
        setSearch(String(id));
        if (id === orderId) {
            if (!order.loading) order.reload();
        } else {
            setOrderId(id);
        }
    }

    function lookup(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        const value = search.trim();
        const id = Number(value);
        if (!/^\d+$/.test(value) || !Number.isSafeInteger(id) || id <= 0) {
            setSearchError("Введите номер заказа целиком, только цифры.");
            return;
        }
        openOrder(id);
    }

    return (
        <div className="market-purchases">
            <section
                className="actions-section market-lookup"
                aria-label="Поиск заказов"
            >
                <form className="market-form" onSubmit={lookup} noValidate>
                    <label className="market-field">
                        <span className="field-label">Номер заказа</span>
                        <input
                            className="field-input"
                            inputMode="numeric"
                            value={search}
                            aria-invalid={!!searchError || undefined}
                            aria-describedby={
                                searchError ? searchErrorId : undefined
                            }
                            onChange={(event) => {
                                setSearch(event.target.value);
                                setSearchError(null);
                            }}
                        />
                    </label>
                    <button className="btn-primary" type="submit">
                        Найти заказ
                    </button>
                </form>
                {searchError && (
                    <p id={searchErrorId} className="field-error" role="alert">
                        {searchError}
                    </p>
                )}
                <details className="market-order-list">
                    <summary>Список заказов магазина</summary>
                    {list.loading && (
                        <p className="market-note" role="status">
                            Загружаем список…
                        </p>
                    )}
                    {list.error && (
                        <LoadError message={list.error} onRetry={list.reload} />
                    )}
                    {list.data?.length === 0 && (
                        <p className="market-note">
                            В списке нет заказов. Можно искать по номеру.
                        </p>
                    )}
                    {!!list.data?.length && (
                        <ul>
                            {list.data.map(({ order_id, created_at }) => (
                                <li key={order_id}>
                                    <button
                                        type="button"
                                        className="link-button"
                                        onClick={() => openOrder(order_id)}
                                    >
                                        Заказ № {order_id}
                                    </button>
                                    {created_at && (
                                        <span className="market-note">
                                            {formatTimestamp(created_at)}
                                        </span>
                                    )}
                                </li>
                            ))}
                        </ul>
                    )}
                </details>
            </section>
            {order.loading && <p role="status">Загружаем заказ № {orderId}…</p>}
            {order.error && (
                <LoadError message={order.error} onRetry={order.reload} />
            )}
            {!orderId && (
                <p className="market-note">
                    Введите номер или выберите заказ из списка.
                </p>
            )}
            {order.data && (
                <section
                    className="actions-section"
                    aria-labelledby="purchase-order-title"
                >
                    <div className="section-head">
                        <h3 className="section-title" id="purchase-order-title">
                            Заказ № {order.data.order_id}
                        </h3>
                    </div>
                    {savedSku !== null && (
                        <p className="field-success market-saved" role="status">
                            Позиция {savedSku} сохранена.
                        </p>
                    )}
                    {order.data.items.length === 0 ? (
                        <p className="empty-state">
                            В этом заказе нет позиций.
                        </p>
                    ) : (
                        <div
                            className="table-wrap"
                            role="region"
                            tabIndex={0}
                            aria-labelledby="purchase-order-title"
                        >
                            <table className="action-table market-table">
                                <thead>
                                    <tr>
                                        <th scope="col">Товар</th>
                                        <th scope="col" className="col-money">
                                            Количество
                                        </th>
                                        <th scope="col">Поставщик</th>
                                        <th scope="col" className="col-money">
                                            Себестоимость за ед.
                                        </th>
                                        <th scope="col">Действие</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {order.data.items.map((item) => (
                                        <tr key={item.shop_sku}>
                                            <th scope="row">
                                                {item.offer_name ||
                                                    item.shop_sku}
                                                {item.offer_name && (
                                                    <span className="market-sku">
                                                        {item.shop_sku}
                                                    </span>
                                                )}
                                            </th>
                                            <td className="col-money">
                                                {item.quantity ?? "—"}
                                            </td>
                                            <td>{item.supplier ?? "—"}</td>
                                            <td className="col-money">
                                                {item.cost_price === null
                                                    ? "Не указана"
                                                    : money(item.cost_price)}
                                            </td>
                                            <td>
                                                <button
                                                    type="button"
                                                    className="btn-ghost btn-ghost--small"
                                                    aria-label={`Изменить закупку: ${item.shop_sku}`}
                                                    disabled={order.loading}
                                                    onClick={() =>
                                                        setEditing(item)
                                                    }
                                                >
                                                    Изменить
                                                </button>
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}
                </section>
            )}
            {editing && order.data && (
                <PurchaseItemDialog
                    target={{
                        campaignId,
                        orderId: order.data.order_id,
                        sku: editing.shop_sku,
                    }}
                    initialItem={editing}
                    onDismiss={() => setEditing(null)}
                    onSaved={(item) => {
                        order.update((current) => ({
                            ...current,
                            items: current.items.map((position) =>
                                position.shop_sku === item.shop_sku
                                    ? item
                                    : position,
                            ),
                        }));
                        setEditing(null);
                        setSavedSku(item.shop_sku);
                    }}
                />
            )}
        </div>
    );
}
