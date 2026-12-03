import { useEffect, useState, type ReactNode } from "react";
import { api, ApiError, type FinanceStore } from "../api";

type Load<T> = (signal: AbortSignal) => Promise<T>;

export function useFinanceData<T>(load: Load<T> | null, fallback: string) {
    const [revision, setRevision] = useState(0);
    const [result, setResult] = useState<{
        load: Load<T>;
        revision: number;
        data: T | null;
        error: string | null;
    } | null>(null);

    useEffect(() => {
        if (!load) return;
        const controller = new AbortController();
        const { signal } = controller;
        load(signal).then(
            (data) => {
                if (!signal.aborted) setResult({ load, revision, data, error: null });
            },
            (error: unknown) => {
                if (signal.aborted) return;
                setResult((previous) => ({
                    load,
                    revision,
                    data: previous?.load === load ? previous.data : null,
                    error: financeError(error, fallback),
                }));
            },
        );
        return () => controller.abort();
    }, [load, fallback, revision]);

    const current = result?.load === load ? result : null;
    return {
        data: current?.data ?? null,
        error: current?.revision === revision ? current.error : null,
        loading: load !== null && current?.revision !== revision,
        reload: () => setRevision((value) => value + 1),
        update: (change: (data: T) => T) => setResult((previous) => (
            previous?.load === load && previous.data !== null
                ? { ...previous, data: change(previous.data) }
                : previous
        )),
    };
}

export function financeError(error: unknown, fallback: string): string {
    return error instanceof ApiError ? `${fallback}: ${error.detail}` : `${fallback}.`;
}

export function MarketPage({ title, subtitle, children }: {
    title: string;
    subtitle: string;
    children: (stores: FinanceStore[]) => ReactNode;
}) {
    const stores = useFinanceData(api.getFinanceStores, "Не удалось загрузить магазины");
    return (
        <main className="content market-page">
            <div className="content-head">
                <div>
                    <h2 className="page-title">{title}</h2>
                    <p className="page-subtitle">{subtitle}</p>
                </div>
            </div>
            {stores.loading && <p role="status">Загружаем магазины…</p>}
            {stores.error && <LoadError message={stores.error} onRetry={stores.reload} />}
            {stores.data?.length === 0 && (
                <section className="actions-section empty-state">Нет подключённых магазинов Яндекс Маркета.</section>
            )}
            {!!stores.data?.length && children(stores.data)}
        </main>
    );
}

export function StoreField({ stores, value, onChange, disabled }: {
    stores: FinanceStore[];
    value: number;
    onChange: (campaignId: number) => void;
    disabled?: boolean;
}) {
    return (
        <label className="market-field market-field--store">
            <span className="field-label">Магазин</span>
            <select className="field-input" value={value} disabled={disabled}
                onChange={(event) => onChange(Number(event.target.value))}>
                {stores.map(({ campaign_id }) => (
                    <option key={campaign_id} value={campaign_id}>№ {campaign_id}</option>
                ))}
            </select>
        </label>
    );
}

export function LoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
    return (
        <div className="market-load-error">
            <p className="field-error field-error--block" role="alert">{message}</p>
            <button type="button" className="btn-ghost btn-ghost--small" onClick={onRetry}>
                Повторить загрузку
            </button>
        </div>
    );
}

export function formatDecimal(value: string | null, unit = ""): string {
    if (value === null) return "—";
    const parts = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(value);
    const number = parts
        ? parts[1] + parts[2].replace(/\B(?=(\d{3})+(?!\d))/g, "\u00a0") + (parts[3] ? `,${parts[3]}` : "")
        : value;
    return unit ? `${number}\u00a0${unit}` : number;
}

export function money(value: string | null): string {
    return formatDecimal(value, "₽");
}

export function formatDate(value: string): string {
    const [year, month, day] = value.split("-");
    return `${day}.${month}.${year}`;
}

export function formatTimestamp(value: string | null): string {
    if (value === null) return "—";
    const timestamp = new Date(value);
    return Number.isNaN(timestamp.getTime()) ? value : timestamp.toLocaleString("ru-RU");
}
