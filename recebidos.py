"""
recebidos.py — Documentos que o cliente envia pelo portal (plantas, laudo anterior, fotos...).

Os arquivos ficam guardados no banco do sistema. Você é avisado por e-mail e no menu do sistema,
e baixa tudo em 🌐 Portal do cliente → Documentos recebidos.
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd

import banco

LIMITE_MB = 10
MAX_POR_ENVIO = 5
EXTENSOES = ["pdf", "jpg", "jpeg", "png", "heic", "dwg", "dxf", "doc", "docx", "xls", "xlsx", "zip", "txt"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS documentos_recebidos (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente        TEXT NOT NULL,
    email          TEXT,
    solicitacao_id INTEGER,
    nome           TEXT NOT NULL,
    mime           TEXT,
    tamanho        INTEGER,
    conteudo       BLOB,
    observacao     TEXT,
    recebido_em    TEXT,
    visto          INTEGER DEFAULT 0
);
"""


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def _ler(sql: str, params: tuple = ()) -> pd.DataFrame:
    with banco.conectar() as con:
        return pd.read_sql_query(sql, con, params=params)


def validar(arquivos: list) -> str | None:
    """Mensagem de erro, ou None se estiver tudo certo."""
    if len(arquivos) > MAX_POR_ENVIO:
        return f"Envie no máximo {MAX_POR_ENVIO} arquivos por vez."
    for a in arquivos:
        if a.size > LIMITE_MB * 1024 * 1024:
            return f"O arquivo {a.name} passa de {LIMITE_MB} MB."
    return None


def salvar(cliente: str, email: str, arquivos: list, observacao: str = "",
           solicitacao_id: int | None = None) -> int:
    """`arquivos`: itens do st.file_uploader. Devolve quantos foram salvos."""
    preparar()
    agora = datetime.now().isoformat(timespec="seconds")
    with banco.conectar() as con:
        for a in arquivos:
            dados = a.getvalue()
            con.execute("INSERT INTO documentos_recebidos (cliente, email, solicitacao_id, nome, mime, tamanho, "
                        "conteudo, observacao, recebido_em, visto) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                        (cliente, email, solicitacao_id, a.name, a.type or "application/octet-stream",
                         len(dados), dados, (observacao or "").strip(), agora))
    return len(arquivos)


def avisar_empresa(cliente: str, email: str, nomes: list[str], observacao: str) -> None:
    try:
        import email_envio
        para = email_envio.para_empresa()
        if para and email_envio.configurado():
            lista = "\n".join(f"- {n}" for n in nomes)
            email_envio.enviar(para, f"Portal: {cliente} enviou {len(nomes)} documento(s)",
                               f"{cliente} ({email}) enviou pelo portal:\n\n{lista}\n\n"
                               + (f"Observação: {observacao}\n\n" if observacao else "")
                               + "Baixe no sistema em 🌐 Portal do cliente → Documentos recebidos.")
    except Exception:  # noqa: BLE001 — o arquivo já está salvo; o aviso é extra
        pass


def do_cliente(cliente: str) -> pd.DataFrame:
    preparar()
    return _ler("SELECT id, nome, tamanho, observacao, recebido_em, visto FROM documentos_recebidos "
                "WHERE cliente = ? ORDER BY recebido_em DESC, id DESC", (cliente,))


def todos(so_novos: bool = False) -> pd.DataFrame:
    preparar()
    return _ler("SELECT id, cliente, email, solicitacao_id, nome, mime, tamanho, observacao, recebido_em, visto "
                "FROM documentos_recebidos" + (" WHERE visto = 0" if so_novos else "")
                + " ORDER BY recebido_em DESC, id DESC")


def novos() -> int:
    try:
        preparar()
        with banco.conectar() as con:
            return int(con.execute("SELECT COUNT(*) FROM documentos_recebidos WHERE visto = 0").fetchone()[0])
    except Exception:  # noqa: BLE001
        return 0


def conteudo(doc_id: int) -> bytes:
    with banco.conectar() as con:
        r = con.execute("SELECT conteudo FROM documentos_recebidos WHERE id = ?", (int(doc_id),)).fetchone()
    return bytes(r[0]) if r and r[0] is not None else b""


def marcar_visto(doc_id: int, visto: bool = True) -> None:
    with banco.conectar() as con:
        con.execute("UPDATE documentos_recebidos SET visto = ? WHERE id = ?", (1 if visto else 0, int(doc_id)))


def apagar(doc_id: int) -> None:
    with banco.conectar() as con:
        con.execute("DELETE FROM documentos_recebidos WHERE id = ?", (int(doc_id),))
