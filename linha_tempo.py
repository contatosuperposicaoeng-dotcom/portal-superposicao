"""
linha_tempo.py — Linha do tempo de cada serviço, mostrada ao cliente no portal.

* Eventos manuais: você registra o que aconteceu ("Medição de aterramento feita", com data).
* Eventos automáticos: mudança de etapa no portal e visitas da Agenda de campo marcadas
  como "mostrar ao cliente".
* Fotos: imagens da subpasta FOTOS dentro de PORTAL DO CLIENTE (Google Drive).
"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd

import banco

SCHEMA = """
CREATE TABLE IF NOT EXISTS projeto_eventos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER NOT NULL,
    data       TEXT NOT NULL,
    titulo     TEXT NOT NULL,
    descricao  TEXT,
    visivel    INTEGER DEFAULT 1,
    origem     TEXT DEFAULT 'manual',
    criado_em  TEXT
);
"""

SUGESTOES = ["Visita técnica realizada", "Levantamento em campo", "Medição de resistência de aterramento",
             "Medição de continuidade das descidas", "Inspeção visual do SPDA", "Análise de energia instalada",
             "Material comprado", "Execução iniciada", "Execução concluída", "Relatório em elaboração",
             "Laudo emitido", "ART registrada", "Documentos entregues"]


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def _ler(sql: str, params: tuple = ()) -> pd.DataFrame:
    with banco.conectar() as con:
        return pd.read_sql_query(sql, con, params=params)


def adicionar(projeto_id: int, data: str, titulo: str, descricao: str = "", visivel: bool = True,
              origem: str = "manual") -> None:
    preparar()
    with banco.conectar() as con:
        con.execute("INSERT INTO projeto_eventos (projeto_id, data, titulo, descricao, visivel, origem, criado_em) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (int(projeto_id), str(data)[:10], titulo.strip(), (descricao or "").strip(),
                     1 if visivel else 0, origem, datetime.now().isoformat(timespec="seconds")))


def apagar(evento_id: int) -> None:
    with banco.conectar() as con:
        con.execute("DELETE FROM projeto_eventos WHERE id = ?", (int(evento_id),))


def mudar_visibilidade(evento_id: int, visivel: bool) -> None:
    with banco.conectar() as con:
        con.execute("UPDATE projeto_eventos SET visivel = ? WHERE id = ?", (1 if visivel else 0, int(evento_id)))


def registrar_etapa(projeto_id: int, etapa_antiga: str | None, etapa_nova: str | None) -> None:
    """Chamado quando a etapa mostrada no portal muda: vira um item da linha do tempo."""
    if etapa_nova and etapa_nova != etapa_antiga:
        adicionar(projeto_id, date.today().isoformat(), f"Etapa: {etapa_nova}", origem="etapa")


def eventos(projeto_id: int, so_visiveis: bool = False) -> pd.DataFrame:
    """Eventos do projeto + visitas da agenda, do mais recente para o mais antigo."""
    preparar()
    sql = "SELECT id, data, titulo, descricao, visivel, origem FROM projeto_eventos WHERE projeto_id = ?"
    if so_visiveis:
        sql += " AND visivel = 1"
    ev = _ler(sql, (int(projeto_id),))
    try:  # visitas da Agenda de campo (agenda.py) já realizadas (as de hoje em diante são "próxima visita")
        vis = _ler("SELECT id, data, tipo AS titulo, local AS descricao, mostrar_cliente AS visivel "
                   "FROM agenda WHERE projeto_id = ? AND data < ?" + (" AND mostrar_cliente = 1" if so_visiveis else ""),
                   (int(projeto_id), date.today().isoformat()))
        if not vis.empty:
            vis["origem"] = "agenda"
            vis["id"] = -vis["id"]
            ev = pd.concat([ev, vis], ignore_index=True)
    except Exception:  # noqa: BLE001 — agenda ainda não criada
        pass
    if ev.empty:
        return ev
    return ev.sort_values(["data", "id"], ascending=False)


def proximas_visitas(cliente: str) -> pd.DataFrame:
    """Visitas futuras da agenda marcadas para o cliente ver."""
    try:
        return _ler("SELECT a.data, a.hora_ini, a.tipo, a.local, a.projeto_id FROM agenda a "
                    "LEFT JOIN projetos p ON p.id = a.projeto_id "
                    "WHERE COALESCE(p.cliente, a.cliente) = ? AND a.mostrar_cliente = 1 AND a.data >= ? "
                    "ORDER BY a.data, a.hora_ini", (cliente, date.today().isoformat()))
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


def fotos(cliente: str) -> pd.DataFrame:
    """Imagens da pasta FOTOS (Google Drive) do cliente."""
    try:
        import drive_docs
        arq = drive_docs.arquivos(cliente, so_visiveis=True)
    except Exception:  # noqa: BLE001
        return pd.DataFrame()
    if arq.empty:
        return arq
    return arq[(arq["tipo"] == "Fotos") | arq["mime"].fillna("").str.startswith("image/")]
