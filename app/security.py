"""Trusted user context and the per-transaction tenant/user settings for RLS."""

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

import psycopg


@dataclass(frozen=True)
class TrustedUser:
    """Who is making the request.

    Must only ever be built from something the server verified itself (a signed
    login token, later), never from fields in a client request.
    """

    user_id: int
    tenant_id: int


@contextmanager
def tenant_context(conn: psycopg.Connection, user: TrustedUser) -> Iterator[psycopg.Connection]:
    """Run a block of queries as `user`, inside one transaction.

    set_config(name, value, true) is the parameterized form of SET LOCAL: the
    values vanish at COMMIT or ROLLBACK. The RLS policies read them, so every
    query in the block only sees this user's tenant and documents. Outside the
    block nothing is set and RLS returns no rows at all (fail closed).
    """
    with conn.transaction():
        conn.execute(
            "SELECT set_config('app.current_tenant_id', %s, true), set_config('app.current_user_id', %s, true)",
            (str(user.tenant_id), str(user.user_id)),
        )
        yield conn
