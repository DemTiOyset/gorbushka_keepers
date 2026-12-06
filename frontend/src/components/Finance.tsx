import {
    useCallback,
    useEffect,
    useId,
    useRef,
    useState,
    type FormEvent,
} from "react";
import {
    api,
    type FinanceScope,
    type FinanceStore,
    type FinanceSyncJob,
} from "../api";
import {
    financeError,
    formatDate,
    LoadError,
    MarketPage,
    StoreField,
    useFinanceData,
} from "./FinanceShared";
import FinanceLedger from "./FinanceLedger";
import PurchaseItemDialog, { type PurchaseTarget } from "./PurchaseItemDialog";

const ADVANCE_DELAY_MS = 5000;

export default function Finance() {
    return (
        <MarketPage
            title="Финансы · Яндекс Маркет"
            subtitle="Сверяйте начисления, расходы и прибыль по товарам одного магазина."
        >
            {(stores) => <FinanceWorkspace stores={stores} />}
        </MarketPage>
    );
}

function defaultScope(campaignId: number): FinanceScope {
    const today = new Date();
    const month = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}`;
    return {
        campaign_id: campaignId,
        date_from: `${month}-01`,
        date_to: `${month}-${String(today.getDate()).padStart(2, "0")}`,
    };
}

function FinanceWorkspace({ stores }: { stores: FinanceStore[] }) {
    const [scope, setScope] = useState(() =>
        defaultScope(stores[0].campaign_id),
    );
    const [draft, setDraft] = useState(scope);
    const [rangeError, setRangeError] = useState<string | null>(null);
    const [editing, setEditing] = useState<
        (PurchaseTarget & { fallbackFocus: HTMLButtonElement | null }) | null
    >(null);
    const [saved, setSaved] = useState<string | null>(null);
    const rangeErrorId = useId();
    const load = useCallback(
        (signal: AbortSignal) => api.getFinanceReport(scope, signal),
        [scope],
    );
    const report = useFinanceData(load, "Не удалось загрузить отчёт");
    const sync = useFinanceSync(scope, report.reload);
    const displayedReport = report.data;
    const dirty =
        draft.campaign_id !== scope.campaign_id ||
        draft.date_from !== scope.date_from ||
        draft.date_to !== scope.date_to;

    function updateDraft(patch: Partial<FinanceScope>) {
        setDraft((current) => ({ ...current, ...patch }));
        setRangeError(null);
    }

    function apply(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (sync.running) return;
        const isoDate = /^\d{4}-\d{2}-\d{2}$/;
        if (
            !isoDate.test(draft.date_from) ||
            !isoDate.test(draft.date_to) ||
            draft.date_to < draft.date_from
        ) {
            setRangeError(
                "Укажите обе даты. Дата начала должна быть не позже даты окончания.",
            );
            return;
        }
        if (dirty) {
            sync.reset();
            setSaved(null);
            setScope(draft);
        } else {
            report.reload();
        }
    }

    return (
        <>
            <section
                className="actions-section market-toolbar"
                aria-label="Параметры отчёта"
            >
                <form className="market-form" onSubmit={apply} noValidate>
                    <StoreField
                        stores={stores}
                        value={draft.campaign_id}
                        disabled={sync.running}
                        onChange={(campaign_id) => updateDraft({ campaign_id })}
                    />
                    <label className="market-field market-field--date">
                        <span className="field-label">Дата начала</span>
                        <input
                            type="date"
                            className="field-input"
                            value={draft.date_from}
                            disabled={sync.running}
                            aria-invalid={!!rangeError || undefined}
                            aria-describedby={
                                rangeError ? rangeErrorId : undefined
                            }
                            onChange={(event) =>
                                updateDraft({ date_from: event.target.value })
                            }
                        />
                    </label>
                    <label className="market-field market-field--date">
                        <span className="field-label">Дата окончания</span>
                        <input
                            type="date"
                            className="field-input"
                            value={draft.date_to}
                            disabled={sync.running}
                            aria-invalid={!!rangeError || undefined}
                            aria-describedby={
                                rangeError ? rangeErrorId : undefined
                            }
                            onChange={(event) =>
                                updateDraft({ date_to: event.target.value })
                            }
                        />
                    </label>
                    <button
                        className="btn-primary"
                        type="submit"
                        disabled={sync.running}
                    >
                        Показать отчёт
                    </button>
                </form>
                {rangeError && (
                    <p id={rangeErrorId} className="field-error" role="alert">
                        {rangeError}
                    </p>
                )}
                <div className="market-sync">
                    <button
                        type="button"
                        className="btn-ghost"
                        disabled={dirty || sync.running}
                        onClick={sync.start}
                    >
                        {sync.running
                            ? "Синхронизация…"
                            : sync.job?.status === "pending"
                              ? "Продолжить синхронизацию"
                              : "Загрузить из Маркета"}
                    </button>
                    {dirty ? (
                        <p className="market-note">
                            Покажите отчёт с новыми фильтрами, чтобы загрузить
                            данные из Маркета.
                        </p>
                    ) : (
                        <div className="market-sync-state" role="status">
                            {sync.running && (
                                <>
                                    {sync.job && sync.job.total > 0 && (
                                        <progress
                                            aria-label="Ход синхронизации"
                                            value={sync.job.completed}
                                            max={sync.job.total}
                                        />
                                    )}
                                    <span>
                                        {sync.job && sync.job.total > 0
                                            ? `Готово: ${sync.job.completed} из ${sync.job.total}. `
                                            : "Загружаем данные. "}
                                        {sync.job?.message}
                                    </span>
                                </>
                            )}
                            {!sync.running && sync.job?.status === "done" && (
                                <span>
                                    {sync.job.message ||
                                        "Синхронизация завершена."}
                                </span>
                            )}
                        </div>
                    )}
                </div>
                {sync.error && (
                    <p className="field-error field-error--block" role="alert">
                        {sync.error}
                    </p>
                )}
            </section>
            {report.loading && <p role="status">Загружаем отчёт…</p>}
            {report.error && (
                <LoadError message={report.error} onRetry={report.reload} />
            )}
            {saved && (
                <p className="field-success" role="status">
                    {saved}
                </p>
            )}
            {displayedReport && (
                <FinanceLedger
                    report={displayedReport}
                    onEdit={(orderId, sku, fallbackFocus) => {
                        setSaved(null);
                        setEditing({
                            campaignId: displayedReport.campaign_id,
                            orderId,
                            sku,
                            fallbackFocus,
                        });
                    }}
                />
            )}
            {displayedReport?.rows.length === 0 && (
                <section className="actions-section empty-state">
                    Нет данных за период {formatDate(displayedReport.date_from)}{" "}
                    — {formatDate(displayedReport.date_to)}. Выберите другой
                    период или загрузите данные из Маркета.
                </section>
            )}
            {editing && (
                <PurchaseItemDialog
                    target={editing}
                    focusAfterSave={editing.fallbackFocus}
                    onDismiss={() => setEditing(null)}
                    onSaved={() => {
                        setSaved(
                            `Позиция ${editing.sku} в заказе № ${editing.orderId} сохранена.`,
                        );
                        setEditing(null);
                        report.reload();
                    }}
                />
            )}
        </>
    );
}

interface SyncRun {
    controller: AbortController;
    timer?: number;
}

function useFinanceSync(scope: FinanceScope, reload: () => void) {
    const [job, setJob] = useState<FinanceSyncJob | null>(null);
    const [running, setRunning] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const active = useRef<SyncRun | null>(null);

    useEffect(
        () => () => {
            if (active.current) {
                window.clearTimeout(active.current.timer);
                active.current.controller.abort();
                active.current = null;
            }
        },
        [],
    );

    function start() {
        if (active.current) return;
        const run: SyncRun = {
            controller: new AbortController(),
        };
        active.current = run;
        const { signal } = run.controller;
        const pending = job?.status === "pending" ? job : null;
        setJob(pending);
        setError(null);
        setRunning(true);

        function finish() {
            active.current = null;
            setRunning(false);
        }

        async function step(id?: string) {
            try {
                const next =
                    id === undefined
                        ? await api.startFinanceSync(scope, signal)
                        : await api.getFinanceSyncStatus(id, signal);
                if (signal.aborted) return;
                setJob(next);
                if (next.status === "pending") {
                    // Wait after the response so slow requests never overlap.
                    run.timer = window.setTimeout(
                        () => void step(next.id),
                        ADVANCE_DELAY_MS,
                    );
                } else {
                    finish();
                    if (next.status === "done") reload();
                    else
                        setError(
                            next.message ||
                                "Синхронизация не завершилась. Запустите загрузку ещё раз.",
                        );
                }
            } catch (error) {
                if (signal.aborted) return;
                finish();
                setError(
                    financeError(
                        error,
                        id === undefined
                            ? "Не удалось начать синхронизацию"
                            : "Синхронизация прервалась. Попробуйте продолжить",
                    ),
                );
            }
        }

        // POST повторно ставит незавершённое задание в очередь, а следующие
        // запросы только читают статус, пока Celery worker выполняет работу.
        void step();
    }

    return {
        job,
        running,
        error,
        start,
        reset: () => {
            setJob(null);
            setError(null);
        },
    };
}
