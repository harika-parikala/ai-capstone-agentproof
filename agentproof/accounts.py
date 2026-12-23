import hashlib

from sqlalchemy import select

from . import budget, db


def key_hash(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()


def ensure_tenant(name: str, api_key: str, limit_micro: int) -> int:
    with db.session() as s:
        tenant = s.scalar(select(db.Tenant).where(db.Tenant.name == name))
        if tenant is None:
            tenant = db.Tenant(name=name, api_key_hash=key_hash(api_key))
            s.add(tenant)
            s.flush()
        tenant.api_key_hash = key_hash(api_key)
        set_budget(s, tenant.id, limit_micro)
        return tenant.id


def set_budget(s, tenant_id: int, limit_micro: int) -> None:
    month = budget.month_of(db.utcnow())
    row = s.scalar(select(db.Budget).where(db.Budget.tenant_id == tenant_id, db.Budget.month == month))
    if row:
        row.limit_micro = limit_micro
    else:
        s.add(db.Budget(tenant_id=tenant_id, month=month, limit_micro=limit_micro))


def tenant_for(api_key: str) -> int | None:
    with db.session() as s:
        return s.scalar(select(db.Tenant.id).where(db.Tenant.api_key_hash == key_hash(api_key)))
