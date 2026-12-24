"""Schema canonico base (Fase 0) + estensioni per fase (ADR-0003).

NOTA: `category_pending` e `transactions.category_raw` sono state aggiunte in
F1 (revision 0002, ADR-0013).
"""
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Category(Base):
    """Categoria canonica (tassonomia unica)."""
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)


class CategoryMap(Base):
    """Mappa nome-sorgente -> categoria canonica (ADR-0006)."""
    __tablename__ = "category_map"
    __table_args__ = (UniqueConstraint("source", "source_name", name="uq_source_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String, nullable=False)       # master_sheet | my_finance
    source_name: Mapped[str] = mapped_column(String, nullable=False)  # nome categoria nella fonte
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), nullable=False)


class CategoryPending(Base):
    """Coda riconciliazione categorie ignote (ADR-0006/ADR-0013).

    Risolta = rimossa (nessuno storico di stato): l'assegnazione crea la riga
    in `category_map`, fa backfill di `transactions.category_id` dove
    `category_raw` combacia e `category_id` è NULL, poi elimina la riga qui.
    """
    __tablename__ = "category_pending"
    __table_args__ = (UniqueConstraint("source", "source_name", name="uq_pending_source_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String, nullable=False)       # master_sheet | my_finance
    source_name: Mapped[str] = mapped_column(String, nullable=False)  # nome categoria as-is dalla fonte
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Account(Base):
    """Conto importato as-is (ADR-0006). Rinominabile via display_name."""
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String, nullable=True)


class AccountAlias(Base):
    """Alias di un conto unito (data-ops, ADR-0039, revision 0008).

    `alias` e' un nome raw che oggi risolve al conto `account_id`: il confronto e'
    esatto e sensibile alle maiuscole, come l'unicita' di `accounts.name`. Un alias non
    coincide mai con un `accounts.name` (invariante garantita dal service layer, non
    dallo schema). `ON DELETE CASCADE` e' solo una cintura: le cancellazioni le fa il
    codice applicativo esplicitamente."""
    __tablename__ = "account_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alias: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class SavingsGoal(Base):
    """Obiettivo di risparmio (finanza-obiettivi, revision 0009). Nessuna FK."""
    __tablename__ = "savings_goals"
    __table_args__ = (
        CheckConstraint("length(trim(title)) > 0", name="ck_savings_goals_title_not_blank"),
        CheckConstraint("target_amount > 0", name="ck_savings_goals_target_positive"),
        CheckConstraint(
            "due_date IS NULL OR due_date >= start_date", name="ck_savings_goals_due_after_start"
        ),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    target_amount: Mapped[float] = mapped_column(Float, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class ImportBatch(Base):
    """Audit di ogni import (idempotenza, tracciabilità)."""
    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String, nullable=False)     # master_sheet | my_finance
    filename: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String, default="completed")

    transactions: Mapped[list["Transaction"]] = relationship(back_populates="batch")


class Transaction(Base):
    """Transazione canonica a livello riga.

    `type` a 2 valori: bonifici esclusi (ADR-0007).
    `hash_dedup` = hash di (date@giorno, amount, category_raw, account, type) — ADR-0005/ADR-0013.
    """
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("type IN ('expense','income')", name="ck_type"),
        Index("idx_transactions_date", "date"),
        Index("idx_transactions_account", "account"),
        Index("idx_transactions_category_id", "category_id"),
        Index("idx_transactions_type", "type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String, default="EUR")
    type: Mapped[str] = mapped_column(String, nullable=False)  # expense | income
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)
    category_raw: Mapped[str] = mapped_column(String, nullable=False)  # nome as-is dalla fonte: stabile, nell'hash (ADR-0013)
    account: Mapped[str] = mapped_column(String, default="principale")
    comment: Mapped[str | None] = mapped_column(String, nullable=True)  # editabile: NON nell'hash
    tag: Mapped[str | None] = mapped_column(String, nullable=True)      # editabile: NON nell'hash
    source: Mapped[str] = mapped_column(String, nullable=False)         # master_sheet | my_finance
    import_batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id"), nullable=True)
    hash_dedup: Mapped[str] = mapped_column(String, unique=True, nullable=False)

    batch: Mapped["ImportBatch"] = relationship(back_populates="transactions")


class Settings(Base):
    """Impostazioni utente key/value (F9, ADR-0027).

    Key/value e non colonne tipizzate: ogni impostazione futura è un INSERT,
    non una migrazione (ADR-0027 p.2). Il tipo si applica in lettura, lato
    applicazione. Whitelist/blacklist e precedenza DB > env > default sono
    responsabilità del service layer (T2/T3), non dello schema.
    """
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ChatSession(Base):
    """Sessione di chat AI persistita (F14, ADR-0032). `AUTOINCREMENT` (revision 0007,
    ADR-0037): un id cancellato non viene mai riassegnato a una sessione nuova."""
    __tablename__ = "chat_sessions"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class ChatMessage(Base):
    """Messaggio di una sessione; le cancellazioni le fa il router esplicitamente."""
    __tablename__ = "chat_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user','assistant')", name="ck_chat_messages_role"),
        Index("ix_chat_messages_session_created", "session_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String, nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tools_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
