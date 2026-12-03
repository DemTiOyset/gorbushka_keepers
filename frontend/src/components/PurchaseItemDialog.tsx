import {
    useCallback,
    useEffect,
    useId,
    useLayoutEffect,
    useRef,
    useState,
    type FormEvent,
} from "react";
import { api, type PurchaseItem } from "../api";
import { financeError, LoadError, useFinanceData } from "./FinanceShared";

export interface PurchaseTarget {
    campaignId: number;
    orderId: number;
    sku: string;
}

export default function PurchaseItemDialog({
    target,
    initialItem,
    focusAfterSave,
    onDismiss,
    onSaved,
}: {
    target: PurchaseTarget;
    initialItem?: PurchaseItem;
    focusAfterSave?: HTMLElement | null;
    onDismiss: () => void;
    onSaved: (item: PurchaseItem) => void;
}) {
    const { campaignId, orderId, sku } = target;
    const dialogRef = useRef<HTMLDialogElement>(null);
    const closeRef = useRef<HTMLButtonElement>(null);
    const focusOverride = useRef<HTMLElement | null>(null);
    const [saving, setSaving] = useState(false);
    const titleId = useId();
    const descriptionId = useId();

    const loadOrder = useCallback(
        (signal: AbortSignal) =>
            api.getPurchaseOrder(campaignId, orderId, signal),
        [campaignId, orderId],
    );
    const order = useFinanceData(
        initialItem ? null : loadOrder,
        `Не удалось загрузить заказ № ${orderId}`,
    );
    const item =
        initialItem ??
        order.data?.items.find((position) => position.shop_sku === sku);

    useLayoutEffect(() => {
        const dialog = dialogRef.current;
        if (!dialog) return;
        const opener = document.activeElement;
        dialog.showModal();
        closeRef.current?.focus();
        return () => {
            dialog.close();
            const returnFocus = focusOverride.current ?? opener;
            if (returnFocus instanceof HTMLElement) returnFocus.focus();
        };
    }, []);

    return (
        <dialog
            ref={dialogRef}
            className="modal-card market-dialog"
            aria-labelledby={titleId}
            aria-describedby={descriptionId}
            onCancel={(event) => {
                event.preventDefault();
                if (!saving) onDismiss();
            }}
        >
            <div className="modal-head">
                <h3 id={titleId} className="modal-title">
                    Закупка по позиции
                </h3>
                <button
                    ref={closeRef}
                    type="button"
                    className="btn-icon"
                    aria-label="Закрыть"
                    disabled={saving}
                    onClick={onDismiss}
                >
                    ×
                </button>
            </div>
            <div id={descriptionId} className="modal-text">
                <strong>Заказ № {orderId}</strong> · Магазин № {campaignId}
                <br />
                SKU: {sku}
                {item?.offer_name && <> · {item.offer_name}</>}
            </div>
            {order.loading && (
                <p className="modal-text" role="status">
                    Загружаем позицию…
                </p>
            )}
            {order.error && (
                <div className="modal-body">
                    <LoadError message={order.error} onRetry={order.reload} />
                </div>
            )}
            {order.data && !item && (
                <p className="modal-text market-dialog-notice" role="alert">
                    В этом заказе нет позиции с таким SKU.
                </p>
            )}
            {item && (
                <PurchaseItemForm
                    target={target}
                    item={item}
                    saving={saving}
                    setSaving={setSaving}
                    onDismiss={onDismiss}
                    onSaved={(saved) => {
                        focusOverride.current = focusAfterSave ?? null;
                        onSaved(saved);
                    }}
                />
            )}
        </dialog>
    );
}

function PurchaseItemForm({
    target,
    item,
    saving,
    setSaving,
    onDismiss,
    onSaved,
}: {
    target: PurchaseTarget;
    item: PurchaseItem;
    saving: boolean;
    setSaving: (saving: boolean) => void;
    onDismiss: () => void;
    onSaved: (item: PurchaseItem) => void;
}) {
    const [supplier, setSupplier] = useState(item.supplier ?? "");
    const [cost, setCost] = useState(item.cost_price ?? "");
    const [error, setError] = useState<string | null>(null);
    const [costError, setCostError] = useState(false);
    const costInput = useRef<HTMLInputElement>(null);
    const submit = useRef<AbortController | null>(null);
    const hintId = useId();
    const errorId = useId();

    useEffect(() => {
        costInput.current?.focus({ preventScroll: true });
        return () => submit.current?.abort();
    }, []);

    async function save(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (submit.current) return;
        const entered = cost.trim();
        const normalized =
            entered === item.cost_price ? entered : entered.replace(",", ".");
        if (
            normalized &&
            normalized !== item.cost_price &&
            !/^\d+(?:\.\d+)?$/.test(normalized)
        ) {
            setCostError(true);
            setError(
                "Укажите неотрицательную цену, например 1250,50, или оставьте поле пустым.",
            );
            costInput.current?.focus();
            return;
        }
        setError(null);
        setCostError(false);
        setSaving(true);
        const controller = new AbortController();
        submit.current = controller;
        try {
            const saved = await api.updatePurchaseItem(
                target.campaignId,
                target.orderId,
                {
                    shop_sku: target.sku,
                    supplier: supplier.trim() || null,
                    cost_price: normalized || null,
                },
                controller.signal,
            );
            if (!controller.signal.aborted) onSaved(saved);
        } catch (error) {
            if (!controller.signal.aborted)
                setError(financeError(error, "Не удалось сохранить позицию"));
        } finally {
            submit.current = null;
            if (!controller.signal.aborted) setSaving(false);
        }
    }

    return (
        <form onSubmit={save} aria-busy={saving}>
            <div className="modal-body market-dialog-fields">
                <label className="market-field">
                    <span className="field-label">Поставщик</span>
                    <input
                        className="field-input"
                        value={supplier}
                        disabled={saving}
                        onChange={(event) => setSupplier(event.target.value)}
                    />
                </label>
                <label className="market-field">
                    <span className="field-label">
                        Себестоимость единицы, ₽
                    </span>
                    <input
                        ref={costInput}
                        className="field-input"
                        inputMode="decimal"
                        value={cost}
                        disabled={saving}
                        aria-invalid={costError || undefined}
                        aria-describedby={
                            costError ? `${hintId} ${errorId}` : hintId
                        }
                        onChange={(event) => {
                            setCost(event.target.value);
                            if (costError) {
                                setCostError(false);
                                setError(null);
                            }
                        }}
                    />
                </label>
                <p id={hintId} className="market-note">
                    Пустое поле — себестоимость не указана. 0 — нулевая
                    себестоимость.
                </p>
                {error && (
                    <p
                        id={errorId}
                        className="field-error field-error--block"
                        role="alert"
                    >
                        {error}
                    </p>
                )}
            </div>
            <div className="modal-actions">
                <button
                    type="button"
                    className="btn-ghost"
                    disabled={saving}
                    onClick={onDismiss}
                >
                    Отмена
                </button>
                <button type="submit" className="btn-primary" disabled={saving}>
                    {saving ? "Сохраняем…" : "Сохранить"}
                </button>
            </div>
        </form>
    );
}
