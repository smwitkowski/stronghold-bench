"""Cleanup for evaluation-owned player clients."""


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
