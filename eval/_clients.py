"""Cleanup for evaluation-owned player clients."""

from contextlib import contextmanager, suppress


@contextmanager
def player_clients(container, seats):
    """Close each acquired client without masking setup or play failures."""
    with closing_clients() as clients:
        for seat in seats:
            clients[seat] = container.client(seat)
        yield clients


@contextmanager
def closing_clients():
    """Track clients as they are acquired, including during partial setup."""
    clients = {}
    try:
        yield clients
    except BaseException:
        with suppress(Exception):
            close_clients(clients.values())
        raise
    else:
        close_clients(clients.values())


def close_clients(clients):
    """Attempt each close in seat order, then raise the first failure."""
    first_error = None
    for client in clients:
        try:
            client.close()
        except Exception as exc:
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error
