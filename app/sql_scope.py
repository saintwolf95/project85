"""Composición SQL de confianza: nunca recibe alias ni valores del usuario."""


def join_cliente(ventas_alias: str, *, opcional: bool = False) -> str:
    if ventas_alias not in {"v", "vh", "s"}:
        raise ValueError("Alias de ventas no registrado")
    tipo = "LEFT JOIN" if opcional else "JOIN"
    return f"{tipo} clientes c ON c.id = {ventas_alias}.cliente_id AND c.empresa_id = :empresa_id"
