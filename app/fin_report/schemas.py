import re
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


def to_snake_case(value: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", value).lower()


class AccrualTransaction(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_snake_case,
        populate_by_name=True,
        extra="ignore",
    )

    # Информация о бизнесе
    business_id: int | None = None
    model: str | None = None
    partner_id: int | None = None
    shop_name: str | None = None
    inn: str | None = None
    placement_contract: str | None = None
    promotion_contract: str | None = None

    # Информация о заказе
    order_id: int | None = None
    order_creation_date: str | None = None
    order_delivery_date: str | None = None
    claim_number: str | None = None
    order_type: str | None = None

    # Информация о товаре
    shop_sku: str | None = None
    offer_name: str | None = None
    count: int | None = None

    # Финансовая информация
    transaction_sum: Decimal | None = None
    transaction_source: str | None = None

    # Информация об акте
    act_id: int | None = None
    act_date: str | None = None

    # Информация о транзакции
    transaction_date: str | None = None
    transaction_id: str | None = None


class FinancialTransaction(BaseModel):
    """Финансовая транзакция из отчёта united-netting Яндекс Маркета."""

    model_config = ConfigDict(
        extra="ignore",
        alias_generator=to_snake_case,
        populate_by_name=True,
    )

    # Информация о бизнесе

    business_id: int = Field(description="ID бизнес-аккаунта Яндекс Маркета.")

    model: Optional[str] = Field(
        default=None, description="Модель работы магазина: FBY, FBS, DBS и т. д."
    )

    partner_id: Optional[int] = Field(
        default=None, description="ID магазина (партнёра) в Яндекс Маркете."
    )

    shop_name: Optional[str] = Field(default=None, description="Название магазина.")

    inn: Optional[str] = Field(default=None, description="ИНН продавца.")

    # Информация о транзакции

    transaction_id: str = Field(description="Уникальный ID финансовой транзакции.")

    transaction_date: date = Field(description="Дата финансовой транзакции.")

    transaction_type: str = Field(
        description="Тип транзакции: начисление, удержание, корректировка и т. д."
    )

    transaction_source: Optional[str] = Field(
        default=None, description="Источник финансовой операции."
    )

    transaction_sum: Decimal = Field(
        description="Сумма финансовой транзакции. Использовать для учёта начислений и удержаний."
    )

    payment_status: Optional[str] = Field(
        default=None, description="Статус финансовой операции."
    )

    # Информация о заказе

    order_id: Optional[int] = Field(
        default=None, description="ID заказа или отгрузки в Яндекс Маркете."
    )

    shop_order_id: Optional[str] = Field(
        default=None, description="Внутренний номер заказа продавца."
    )

    order_creation_date: Optional[date] = Field(
        default=None, description="Дата создания заказа."
    )

    order_delivery_date: Optional[date] = Field(
        default=None, description="Дата доставки заказа покупателю."
    )

    order_type: Optional[str] = Field(default=None, description="Тип заказа.")

    # Информация о товаре или услуге

    shop_sku: Optional[str] = Field(
        default=None, description="SKU товара в системе продавца."
    )

    offer_or_service_name: Optional[str] = Field(
        default=None,
        description="Название товара, за который начислены деньги, или услуги, за которую удержаны деньги.",
    )

    count: Optional[int] = Field(
        default=None, description="Количество товаров или единиц услуги в транзакции."
    )

    # НДС

    vat_rate: Optional[str] = Field(
        default=None, description="Ставка НДС для финансовой операции."
    )

    vat_sum: Optional[Decimal] = Field(
        default=None, description="Сумма НДС по финансовой операции."
    )

    # Документы

    act_id: Optional[str] = Field(
        default=None, description="Номер акта об оказанных услугах или УПД."
    )

    act_date: Optional[date] = Field(
        default=None, description="Дата акта об оказанных услугах или УПД."
    )

    # Платёжное поручение

    bank_order_id: Optional[int] = Field(
        default=None, description="Номер банковского платёжного поручения."
    )

    bank_order_date: Optional[date] = Field(
        default=None, description="Дата банковского платёжного поручения."
    )

    bank_sum: Optional[Decimal] = Field(
        default=None,
        description="Сумма платёжного поручения или сумма, удерживаемая за услуги.",
    )

    # Дополнительная информация

    claim_number: Optional[str] = Field(
        default=None, description="Номер и дата претензии, связанной с транзакцией."
    )

    bonus_account_year_month: Optional[str] = Field(
        default=None,
        description="Расчётный период премии за участие в совместных акциях.",
    )

    comments: Optional[str] = Field(
        default=None,
        description="Дополнительные комментарии Яндекс Маркета к транзакции.",
    )
