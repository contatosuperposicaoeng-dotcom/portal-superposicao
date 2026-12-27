"""
pendencias.py — "Pendências do seu prédio" no Portal do Cliente.

Mostra as não conformidades do último laudo finalizado de cada serviço do cliente (relatório de campo).
O cliente pode:
  * informar que corrigiu uma pendência (com comentário e fotos) → vira uma solicitação
    "Manutenção / correção" para a equipe conferir, com as fotos em 📥 Documentos recebidos;
  * pedir o orçamento do que falta com um toque → vira uma solicitação "Orçamento de novo serviço".
A pendência informada continua no laudo: só a reinspeção confirma a correção.
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd

import banco

SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_nc_cliente (
    nc_id          INTEGER PRIMARY KEY,
    cliente        TEXT,
    email          TEXT,
    comentario     TEXT,
    solicitacao_id INTEGER,
    informado_em   TEXT
);
"""
ORDEM_RISCO = {"Alto": 0, "Alta": 0, "Médio": 1, "Média": 1, "Baixo": 2, "Baixa": 2}


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def _ler(sql: str, params: tuple = ()) -> pd.DataFrame:
    with banco.conectar() as con:
        cur = con.execute(sql, params)
        cols = [c[0] for c in cur.description] if cur.description else []
        return pd.DataFrame(cur.fetchall(), columns=cols)


def do_cliente(cliente: str, projeto_ids: list[int] | None = None) -> pd.DataFrame:
    """NCs do último laudo finalizado de cada serviço do cliente (com o que o cliente já informou)."""
    preparar()
    try:
        ins = _ler("SELECT i.id, i.projeto_id, i.numero, i.data, i.modelo FROM inspecoes i "
                   "JOIN projetos p ON p.id = i.projeto_id "
                   "WHERE p.cliente = ? AND i.status = 'Finalizado' ORDER BY i.data DESC, i.id DESC", (cliente,))
    except Exception:  # noqa: BLE001  (relatório de campo ainda não usado)
        return pd.DataFrame()
    if ins.empty:
        return pd.DataFrame()
    if projeto_ids is not None:
        ins = ins[ins["projeto_id"].isin(projeto_ids)]
    ultimos = ins.drop_duplicates("projeto_id")
    if ultimos.empty:
        return pd.DataFrame()
    marcas = ",".join("?" * len(ultimos))
    ncs = _ler(f"SELECT n.id, n.inspecao_id, n.titulo, n.descricao, n.local, n.risco, n.recomendacao, n.referencia, "
               f"c.informado_em, c.comentario FROM inspecao_ncs n LEFT JOIN portal_nc_cliente c ON c.nc_id = n.id "
               f"WHERE n.inspecao_id IN ({marcas}) ORDER BY n.id", tuple(int(i) for i in ultimos["id"]))
    if ncs.empty:
        return ncs
    info = ultimos.set_index("id")
    ncs["projeto_id"] = ncs["inspecao_id"].map(info["projeto_id"])
    ncs["laudo"] = ncs["inspecao_id"].map(info["numero"])
    ncs["laudo_data"] = ncs["inspecao_id"].map(info["data"])
    ncs["ordem"] = ncs["risco"].map(lambda r: ORDEM_RISCO.get(str(r).strip(), 3))
    return ncs.sort_values(["informado_em", "ordem", "id"], na_position="first")


def _da_conta(nc_id: int, cliente: str) -> bool:
    r = _ler("SELECT 1 FROM inspecao_ncs n JOIN inspecoes i ON i.id = n.inspecao_id JOIN projetos p "
             "ON p.id = i.projeto_id WHERE n.id = ? AND p.cliente = ?", (int(nc_id), cliente))
    return not r.empty


def informar_corrigida(nc_id: int, cliente: str, email: str, comentario: str, fotos: list,
                       criar_solicitacao) -> int | None:
    """criar_solicitacao(tipo, local, descricao, projeto_id) -> id. Devolve o id da solicitação."""
    if not _da_conta(nc_id, cliente):
        return None
    preparar()
    n = _ler("SELECT n.titulo, n.local, i.numero, i.projeto_id FROM inspecao_ncs n JOIN inspecoes i "
             "ON i.id = n.inspecao_id WHERE n.id = ?", (int(nc_id),)).iloc[0]
    desc = (f"O cliente informou que corrigiu a pendência do laudo {n.numero}: {n.titulo}"
            + (f" ({n.local})" if n.local else "") + "."
            + (f"\nComentário: {comentario.strip()}" if comentario.strip() else "")
            + (f"\n{len(fotos)} foto(s) em 📥 Documentos recebidos." if fotos else "")
            + "\nConferir na próxima visita/reinspeção.")
    sol_id = criar_solicitacao("Manutenção / correção", n.local or "", desc, int(n.projeto_id))
    if fotos:
        import recebidos
        recebidos.salvar(cliente, email, fotos, f"Correção informada: {n.titulo}", sol_id)
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO portal_nc_cliente (nc_id, cliente, email, comentario, solicitacao_id, "
                    "informado_em) VALUES (?, ?, ?, ?, ?, ?)",
                    (int(nc_id), cliente, email, comentario.strip(), sol_id, datetime.now().isoformat(timespec="seconds")))
    return sol_id


def texto_orcamento(ncs: pd.DataFrame) -> str:
    linhas = [f"- {r.titulo}" + (f" ({r.local})" if isinstance(r.local, str) and r.local else "")
              + (f" — risco {r.risco}" if isinstance(r.risco, str) and r.risco else "") for r in ncs.itertuples()]
    laudos = ", ".join(sorted({str(x) for x in ncs["laudo"].dropna()}))
    return f"Orçamento da adequação das pendências do laudo {laudos}:\n" + "\n".join(linhas)


def informadas_da_inspecao(inspecao_id: int) -> dict[int, str]:
    """Para a tela do relatório de campo: nc_id -> data em que o cliente informou a correção."""
    try:
        preparar()
        df = _ler("SELECT c.nc_id, c.informado_em FROM portal_nc_cliente c JOIN inspecao_ncs n ON n.id = c.nc_id "
                  "WHERE n.inspecao_id = ?", (int(inspecao_id),))
        return dict(zip(df["nc_id"].astype(int), df["informado_em"]))
    except Exception:  # noqa: BLE001
        return {}
