// API клиент: общается с бэкендом через /api-префикс (Caddy проксирует на FastAPI).
// JWT-токен хранится в localStorage и автоматически добавляется в заголовки.

const API_PREFIX = "/api";

export interface TokenResponse {
    access_token: string;
    token_type: string;
}

export interface AuditAction {
    id: number;
    actor: string;
    action: string;
    money: number;
}

// Ответ POST /audit/action: action + пересчитанные итоги.
export interface AuditActionCreateResponse extends AuditAction {
    current_cash: number;
    cash_by_day: number;
}

export interface AuditDay {
    initial_cash: number;
    current_cash: number;
    creation_date: string;
    actions: AuditAction[];
    cash_by_day: number | null;
}

export interface DeleteResponse {
    status: string;
    message: string;
    cash_by_day: number;
    current_cash: number;
}

// --- Заказы ---

export interface OrderItemResponse {
    id: number;
    order_id: number;
    offer_id: string;
    offer_name: string;
    count: number;
    returned_count: number | null;
    is_returned_finished: boolean;
    return_type: string | null;
    payment: number;
    subsidy: number;
    cashback: number;
    vat: number;
}

export interface OrderResponse {
    order_id: number;
    campaign_id: number;
    created_at: string;
    status: string;
    expected_payout: number;
    payout: number | null;
    is_cancelled: boolean;
    has_returned: boolean;
    items: OrderItemResponse[];
}

export interface OrdersDayResponse {
    orders: OrderResponse[];
}

export interface CancellationsAndReturnsResponse {
    cancellations: OrderResponse[];
    returns: OrderItemResponse[];
}

export interface FinanceStore {
    campaign_id: number;
}

export interface FinanceScope {
    campaign_id: number;
    date_from: string;
    date_to: string;
}

export interface FinanceReportRow {
    shop_sku: string;
    offer_name: string | null;
    selling_price: string | null;
    cost_price: string | null;
    sold_quantity: number | null;
    returned_quantity: number | null;
    unredeemed_quantity: number | null;
    total_accruals: string | null;
    total_refunds: string | null;
    other_adjustments: string | null;
    net_accruals: string | null;
    direct_product_expenses: string | null;
    allocated_order_expenses: string | null;
    allocated_general_expenses: string | null;
    total_expenses: string | null;
    net_marketplace_income: string | null;
    total_cost_price: string | null;
    inventory_losses: string | null;
    actual_profit: string | null;
    actual_profit_per_unit: string | null;
    actual_profit_margin: string | null;
    expected_total_expenses: string | null;
    expected_total_expenses_min: string | null;
    expected_total_expenses_max: string | null;
    expected_profit: string | null;
    expected_profit_min: string | null;
    expected_profit_max: string | null;
    expected_profit_margin: string | null;
    profit_deviation: string | null;
    expenses_deviation: string | null;
    missing_cost_order_ids: number[];
    warnings: string[];
}

export interface FinanceReportData extends FinanceScope {
    business_id: number;
    partner_id: number | null;
    synced_at: string | null;
    data_through: string | null;
    preliminary: boolean;
    warnings: string[];
    unallocated_expenses: string | null;
    rows: FinanceReportRow[];
}

export interface FinanceSyncJob {
    id: string;
    status: "pending" | "done" | "failed";
    completed: number;
    total: number;
    message: string | null;
}

export interface PurchaseOrderSummary {
    order_id: number;
    created_at: string | null;
}

export interface PurchaseItemUpdate {
    shop_sku: string;
    supplier: string | null;
    cost_price: string | null;
}

export interface PurchaseItem extends PurchaseItemUpdate {
    offer_name: string | null;
    quantity: number | null;
}

export interface PurchaseOrder {
    order_id: number;
    campaign_id: number;
    items: PurchaseItem[];
}

export class ApiError extends Error {
    status: number;
    detail: string;

    constructor(status: number, detail: string) {
        super(detail);
        this.status = status;
        this.detail = detail;
    }
}

// Имя события, которое рассылается при потере авторизации (401 от бэкенда).
export const AUTH_UNAUTHORIZED_EVENT = "auth:unauthorized";

/** Сбрасывает сессию и оповещает приложение, что пользователь разлогинен.
 * App.tsx слушает событие и переключается на страницу входа. */
function handleUnauthorized() {
    localStorage.removeItem("access_token");
    localStorage.removeItem("username");
    window.dispatchEvent(new CustomEvent(AUTH_UNAUTHORIZED_EVENT));
}

function authHeaders(): HeadersInit {
    const token = localStorage.getItem("access_token");
    return token
        ? {
              Authorization: `Bearer ${token}`,
              "Content-Type": "application/json",
          }
        : { "Content-Type": "application/json" };
}

async function parseError(res: Response): Promise<never> {
    let detail = `Ошибка ${res.status}`;
    try {
        const body = await res.json();
        if (body?.detail) {
            detail =
                typeof body.detail === "string"
                    ? body.detail
                    : JSON.stringify(body.detail);
        }
    } catch {
        // не JSON — оставляем дефолт
    }

    // 401 — токен невалиден/просрочен: чистим сессию и кидаем пользователя
    // на страницу входа.
    if (res.status === 401) {
        handleUnauthorized();
    }

    throw new ApiError(res.status, detail);
}

async function financeRequest<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await fetch(`${API_PREFIX}/finance${path}`, {
        ...init,
        headers: authHeaders(),
    });
    if (!res.ok) await parseError(res);
    return res.json();
}

export const api = {
    getFinanceStores(signal?: AbortSignal): Promise<FinanceStore[]> {
        return financeRequest("/stores", { signal });
    },

    getFinanceReport(
        scope: FinanceScope,
        signal?: AbortSignal,
    ): Promise<FinanceReportData> {
        const query = new URLSearchParams({
            campaign_id: String(scope.campaign_id),
            date_from: scope.date_from,
            date_to: scope.date_to,
        });
        return financeRequest(`/report?${query}`, { signal });
    },

    startFinanceSync(
        scope: FinanceScope,
        signal?: AbortSignal,
    ): Promise<FinanceSyncJob> {
        return financeRequest("/sync", {
            method: "POST",
            body: JSON.stringify(scope),
            signal,
        });
    },

    advanceFinanceSync(
        id: string,
        signal?: AbortSignal,
    ): Promise<FinanceSyncJob> {
        return financeRequest(`/sync/${encodeURIComponent(id)}/advance`, {
            method: "POST",
            signal,
        });
    },

    getPurchaseOrders(
        campaignId: number,
        signal?: AbortSignal,
    ): Promise<PurchaseOrderSummary[]> {
        return financeRequest(`/purchases/orders?campaign_id=${campaignId}`, {
            signal,
        });
    },

    getPurchaseOrder(
        campaignId: number,
        orderId: number,
        signal?: AbortSignal,
    ): Promise<PurchaseOrder> {
        return financeRequest(
            `/purchases/orders/${orderId}?campaign_id=${campaignId}`,
            { signal },
        );
    },

    updatePurchaseItem(
        campaignId: number,
        orderId: number,
        item: PurchaseItemUpdate,
        signal?: AbortSignal,
    ): Promise<PurchaseItem> {
        return financeRequest(
            `/purchases/orders/${orderId}/items?campaign_id=${campaignId}`,
            {
                method: "PUT",
                body: JSON.stringify(item),
                signal,
            },
        );
    },
    async login(username: string, password: string): Promise<TokenResponse> {
        const res = await fetch(`${API_PREFIX}/auth/login`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username, password }),
        });
        if (!res.ok) await parseError(res);
        return res.json();
    },

    async getDay(date: string): Promise<AuditDay> {
        const res = await fetch(`${API_PREFIX}/audit/${date}`, {
            headers: authHeaders(),
        });
        if (!res.ok) await parseError(res);
        return res.json();
    },

    async setInitialCash(initialCash: number) {
        const res = await fetch(
            `${API_PREFIX}/audit/initial_cash?initial_cash=${encodeURIComponent(initialCash)}`,
            {
                method: "POST",
                headers: authHeaders(),
            },
        );
        if (!res.ok) await parseError(res);
        return res.json();
    },

    async createAction(payload: {
        actor: string;
        action: string;
        money: number;
        creation_date?: string;
    }): Promise<AuditActionCreateResponse> {
        const res = await fetch(`${API_PREFIX}/audit/action`, {
            method: "POST",
            headers: authHeaders(),
            body: JSON.stringify(payload),
        });
        if (!res.ok) await parseError(res);
        return res.json();
    },

    async deleteAction(
        auditId: number,
        actionId: number,
    ): Promise<DeleteResponse> {
        const res = await fetch(
            `${API_PREFIX}/audit/action/${auditId}?action_id=${encodeURIComponent(actionId)}`,
            {
                method: "DELETE",
                headers: authHeaders(),
            },
        );
        if (!res.ok) await parseError(res);
        return res.json();
    },

    async getOrders(day: string): Promise<OrdersDayResponse> {
        const res = await fetch(
            `${API_PREFIX}/orders?day=${encodeURIComponent(day)}`,
            {
                headers: authHeaders(),
            },
        );
        if (!res.ok) await parseError(res);
        return res.json();
    },

    async getReturns(): Promise<CancellationsAndReturnsResponse> {
        const res = await fetch(`${API_PREFIX}/returns`, {
            headers: authHeaders(),
        });
        if (!res.ok) await parseError(res);
        return res.json();
    },
};
