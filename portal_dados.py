"""
portal_dados.py — Dados do Portal do Cliente (usado pelo sistema interno e pelo portal).

Tabelas (no mesmo banco do sistema; nenhuma tabela existente é alterada):
  portal_acessos      e-mails autorizados de cada cliente
  portal_codigos      códigos de acesso de uso único (guardados só como hash)
  projeto_portal      o que o cliente vê de cada projeto: etapa, previsão, recado, validade do laudo
  documentos          laudos, ARTs, relatórios e fotos (metadados)
  documentos_arquivos conteúdo dos arquivos (separado, para listar sem carregar os arquivos)
  solicitacoes        pedidos de orçamento, visita, manutenção e renovação feitos pelos clientes

Regra de ouro: toda consulta feita para o portal filtra pelo cliente do e-mail logado.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import date, datetime, timedelta

import pandas as pd

import banco

ETAPAS = ["Agendado", "Em execução", "Elaborando relatório", "Concluído"]
TIPOS_DOCUMENTO = ["Laudo", "ART", "Relatório", "Projeto", "Fotos", "Certificado", "Outro"]
TIPOS_SOLICITACAO = ["Orçamento de novo serviço", "Renovação de laudo", "Visita técnica",
                     "Manutenção / correção", "Dúvida", "Outro"]
STATUS_SOLICITACAO = ["Nova", "Em análise", "Orçamento enviado", "Agendada", "Concluída", "Cancelada"]
LIMITE_ARQUIVO_MB = 25
CODIGO_VALIDADE_MIN = 10
CODIGO_TENTATIVAS = 5
CODIGOS_POR_JANELA = 3          # no máximo 3 códigos por e-mail a cada 15 minutos

SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_acessos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT NOT NULL,
    cliente    TEXT NOT NULL,
    contato    TEXT,
    ativo      INTEGER DEFAULT 1,
    criado_em  TEXT,
    ultimo_acesso TEXT,
    UNIQUE (email, cliente)
);
CREATE TABLE IF NOT EXISTS portal_codigos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT NOT NULL,
    codigo_hash TEXT NOT NULL,
    expira_em  TEXT NOT NULL,
    tentativas INTEGER DEFAULT 0,
    usado      INTEGER DEFAULT 0,
    criado_em  TEXT
);
CREATE TABLE IF NOT EXISTS projeto_portal (
    projeto_id        INTEGER PRIMARY KEY,
    visivel           INTEGER DEFAULT 1,
    etapa             TEXT,
    previsao          TEXT,
    recado            TEXT,
    validade_ate      TEXT,
    atualizado_em     TEXT
);
CREATE TABLE IF NOT EXISTS documentos (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id    INTEGER NOT NULL,
    nome          TEXT NOT NULL,
    tipo          TEXT,
    arquivo_nome  TEXT,
    mime          TEXT,
    tamanho       INTEGER,
    visivel       INTEGER DEFAULT 1,
    enviado_em    TEXT
);
CREATE TABLE IF NOT EXISTS documentos_arquivos (
    documento_id  INTEGER PRIMARY KEY,
    conteudo      BLOB
);
CREATE TABLE IF NOT EXISTS solicitacoes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente       TEXT NOT NULL,
    email         TEXT,
    tipo          TEXT,
    local         TEXT,
    descricao     TEXT,
    projeto_id    INTEGER,
    status        TEXT DEFAULT 'Nova',
    resposta      TEXT,
    criado_em     TEXT,
    atualizado_em TEXT
);
"""


def agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)
        garantir_unidade(con)


def garantir_unidade(con) -> None:
    """Coluna `unidade` em projetos (planta, bloco, filial) — opcional."""
    try:
        cols = [c[1] for c in con.execute("PRAGMA table_info(projetos)").fetchall()]
        if cols and "unidade" not in cols:
            con.execute("ALTER TABLE projetos ADD COLUMN unidade TEXT")
    except Exception:  # noqa: BLE001
        pass


def ler(sql: str, params: tuple = ()) -> pd.DataFrame:
    with banco.conectar() as con:
        return pd.read_sql_query(sql, con, params=params)


def executar(sql: str, params: tuple = ()):
    with banco.conectar() as con:
        return con.execute(sql, params)


def normalizar_email(email: str) -> str:
    return (email or "").strip().lower()


# =============================================================================
# CÓDIGO DE ACESSO
# =============================================================================
def _segredo() -> bytes:
    s = banco._segredo("PORTAL_SEGREDO") or banco._segredo("TURSO_AUTH_TOKEN") or "superposicao-local"
    return s.encode()


def _hash(email: str, codigo: str) -> str:
    return hmac.new(_segredo(), f"{normalizar_email(email)}|{codigo}".encode(), hashlib.sha256).hexdigest()


def clientes_do_email(email: str) -> list[str]:
    df = ler("SELECT cliente FROM portal_acessos WHERE email = ? AND ativo = 1 ORDER BY cliente",
             (normalizar_email(email),))
    return df["cliente"].tolist()


def gerar_codigo(email: str) -> str | None:
    """Cria um código de 6 dígitos para um e-mail autorizado. Devolve None se não puder."""
    email = normalizar_email(email)
    if not clientes_do_email(email):
        return None
    janela = (datetime.now() - timedelta(minutes=15)).isoformat(timespec="seconds")
    recentes = ler("SELECT COUNT(*) AS n FROM portal_codigos WHERE email = ? AND criado_em >= ?",
                   (email, janela))["n"].iloc[0]
    if recentes >= CODIGOS_POR_JANELA:
        return None
    codigo = f"{secrets.randbelow(1_000_000):06d}"
    expira = (datetime.now() + timedelta(minutes=CODIGO_VALIDADE_MIN)).isoformat(timespec="seconds")
    with banco.conectar() as con:
        con.execute("UPDATE portal_codigos SET usado = 1 WHERE email = ? AND usado = 0", (email,))
        con.execute("INSERT INTO portal_codigos (email, codigo_hash, expira_em, criado_em) VALUES (?, ?, ?, ?)",
                    (email, _hash(email, codigo), expira, agora()))
    return codigo


def conferir_codigo(email: str, codigo: str) -> bool:
    email = normalizar_email(email)
    codigo = "".join(ch for ch in (codigo or "") if ch.isdigit())
    with banco.conectar() as con:
        r = con.execute("SELECT id, codigo_hash, expira_em, tentativas FROM portal_codigos "
                        "WHERE email = ? AND usado = 0 ORDER BY id DESC LIMIT 1", (email,)).fetchone()
        if not r:
            return False
        cid, h, expira, tentativas = r
        if tentativas >= CODIGO_TENTATIVAS or expira < agora():
            con.execute("UPDATE portal_codigos SET usado = 1 WHERE id = ?", (cid,))
            return False
        if not hmac.compare_digest(h, _hash(email, codigo)):
            con.execute("UPDATE portal_codigos SET tentativas = tentativas + 1 WHERE id = ?", (cid,))
            return False
        con.execute("UPDATE portal_codigos SET usado = 1 WHERE id = ?", (cid,))
        con.execute("UPDATE portal_acessos SET ultimo_acesso = ? WHERE email = ?", (agora(), email))
    return True


# =============================================================================
# CONSULTAS DO CLIENTE (sempre filtradas pelo cliente)
# =============================================================================
def projetos_do_cliente(cliente: str) -> pd.DataFrame:
    return ler("""
        SELECT p.id, p.descricao, p.tipo_servico, p.status, p.data_inicio, p.unidade,
               COALESCE(pp.etapa, CASE WHEN p.status = 'Concluído' THEN 'Concluído' ELSE 'Em execução' END) AS etapa,
               pp.previsao, pp.recado, pp.validade_ate
        FROM projetos p LEFT JOIN projeto_portal pp ON pp.projeto_id = p.id
        WHERE p.cliente = ? AND p.status NOT IN ('Cancelado', 'Orçamento') AND COALESCE(pp.visivel, 1) = 1
        ORDER BY p.data_inicio DESC, p.id DESC""", (cliente,))


GRUPO_DRIVE = {"Laudo": "Laudos", "ART": "ARTs", "Projeto": "Projetos", "Relatório": "Relatórios",
               "Fotos": "Fotos", "Certificado": "Certificados"}


def documentos_do_cliente(cliente: str) -> pd.DataFrame:
    """Documentos enviados pelo sistema + arquivos da pasta PORTAL DO CLIENTE no Google Drive.
    Coluna `origem`: 'sistema' (id numérico) ou 'drive' (id do Drive)."""
    docs = ler("""
        SELECT d.id, d.projeto_id, d.nome, d.tipo, d.arquivo_nome, d.mime, d.tamanho, d.enviado_em,
               p.descricao AS projeto, p.tipo_servico, p.unidade
        FROM documentos d JOIN projetos p ON p.id = d.projeto_id
        LEFT JOIN projeto_portal pp ON pp.projeto_id = p.id
        WHERE p.cliente = ? AND d.visivel = 1 AND COALESCE(pp.visivel, 1) = 1
              AND p.status NOT IN ('Cancelado', 'Orçamento')
        ORDER BY d.enviado_em DESC, d.id DESC""", (cliente,))
    docs["id"] = docs["id"].astype(str)
    docs["origem"] = "sistema"
    try:
        import drive_docs
        drv = drive_docs.arquivos(cliente, so_visiveis=True)
    except Exception:  # noqa: BLE001 — Drive fora do ar não pode derrubar o portal
        drv = pd.DataFrame()
    if not drv.empty:
        drv = pd.DataFrame({
            "id": drv["drive_id"], "projeto_id": None, "nome": drv["nome"], "tipo": drv["tipo"],
            "arquivo_nome": drv["arquivo_nome"], "mime": drv["mime"].map(drive_docs.mime_download),
            "tamanho": drv["tamanho"], "enviado_em": drv["modificado_em"].fillna("").str[:10],
            "projeto": drv["tipo"].map(lambda t: GRUPO_DRIVE.get(t, "Outros documentos")),
            "tipo_servico": "", "unidade": None, "origem": "drive"})
        docs = pd.concat([drv, docs], ignore_index=True) if not docs.empty else drv
    return docs


def baixar_documento(doc_id: str, origem: str, cliente: str) -> bytes:
    """Download para o portal, sempre conferindo se o documento é do cliente logado."""
    if origem == "drive":
        import drive_docs
        return drive_docs.baixar(doc_id, cliente)
    return arquivo_do_documento(int(doc_id), cliente)


def arquivo_do_documento(documento_id: int, cliente: str | None = None) -> bytes:
    """Conteúdo do arquivo. Com `cliente`, só devolve se o documento for daquele cliente e visível."""
    with banco.conectar() as con:
        if cliente is not None:
            ok = con.execute("SELECT 1 FROM documentos d JOIN projetos p ON p.id = d.projeto_id "
                             "WHERE d.id = ? AND p.cliente = ? AND d.visivel = 1", (documento_id, cliente)).fetchone()
            if not ok:
                return b""
        r = con.execute("SELECT conteudo FROM documentos_arquivos WHERE documento_id = ?", (documento_id,)).fetchone()
    return bytes(r[0]) if r and r[0] is not None else b""


def solicitacoes_do_cliente(cliente: str) -> pd.DataFrame:
    return ler("SELECT id, tipo, local, descricao, status, resposta, criado_em, atualizado_em "
               "FROM solicitacoes WHERE cliente = ? ORDER BY id DESC", (cliente,))


RENOVACOES_DDL = """
CREATE TABLE IF NOT EXISTS renovacoes (
    projeto_id     INTEGER NOT NULL,
    validade_ate   TEXT NOT NULL,
    status         TEXT DEFAULT 'A contatar',
    valor_estimado REAL,
    observacao     TEXT,
    atualizado_em  TEXT,
    PRIMARY KEY (projeto_id, validade_ate)
);
"""


def criar_solicitacao(cliente: str, email: str, tipo: str, local: str, descricao: str,
                      projeto_id: int | None = None) -> int:
    with banco.conectar() as con:
        cur = con.execute("INSERT INTO solicitacoes (cliente, email, tipo, local, descricao, projeto_id, status, "
                          "criado_em, atualizado_em) VALUES (?, ?, ?, ?, ?, ?, 'Nova', ?, ?)",
                          (cliente, normalizar_email(email), tipo, local.strip(), descricao.strip(),
                           projeto_id, agora(), agora()))
        novo = int(cur.lastrowid)
    if projeto_id and tipo == "Renovação de laudo":
        try:  # o pedido entra no funil de renovações do sistema
            with banco.conectar() as con:
                con.executescript(RENOVACOES_DDL)
                r = con.execute("SELECT validade_ate FROM projeto_portal WHERE projeto_id = ?", (projeto_id,)).fetchone()
                if r and r[0]:
                    con.execute("INSERT OR IGNORE INTO renovacoes (projeto_id, validade_ate, status, atualizado_em) "
                                "VALUES (?, ?, 'Pedido pelo cliente', ?)", (projeto_id, r[0], agora()))
                    con.execute("UPDATE renovacoes SET status = 'Pedido pelo cliente', atualizado_em = ? "
                                "WHERE projeto_id = ? AND validade_ate = ? AND status IN ('A contatar', 'Contatado')",
                                (agora(), projeto_id, r[0]))
        except Exception:  # noqa: BLE001
            pass
    return novo


def situacao_validade(validade: str | None) -> tuple[str, int | None]:
    """('vencido' | 'vence_em_breve' | 'em_dia' | 'sem_data', dias restantes)."""
    if not validade:
        return "sem_data", None
    try:
        dias = (date.fromisoformat(str(validade)[:10]) - date.today()).days
    except ValueError:
        return "sem_data", None
    if dias < 0:
        return "vencido", dias
    if dias <= 90:
        return "vence_em_breve", dias
    return "em_dia", dias


# =============================================================================
# ADMINISTRAÇÃO (sistema interno)
# =============================================================================
def salvar_documento(projeto_id: int, nome: str, tipo: str, arquivo_nome: str, mime: str,
                     conteudo: bytes, visivel: bool = True) -> int:
    with banco.conectar() as con:
        cur = con.execute("INSERT INTO documentos (projeto_id, nome, tipo, arquivo_nome, mime, tamanho, visivel, "
                          "enviado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (projeto_id, nome.strip() or arquivo_nome, tipo, arquivo_nome, mime, len(conteudo),
                           1 if visivel else 0, agora()))
        doc_id = int(cur.lastrowid)
        con.execute("INSERT INTO documentos_arquivos (documento_id, conteudo) VALUES (?, ?)", (doc_id, conteudo))
    if visivel:
        try:  # notificação no celular de quem instalou o portal
            import notificacoes
            notificacoes.avisar(notificacoes.cliente_do_projeto(projeto_id), "📄 Documento novo no portal",
                                nome.strip() or arquivo_nome)
        except Exception:  # noqa: BLE001
            pass
    return doc_id


def apagar_documento(documento_id: int) -> None:
    with banco.conectar() as con:
        con.execute("DELETE FROM documentos_arquivos WHERE documento_id = ?", (documento_id,))
        con.execute("DELETE FROM documentos WHERE id = ?", (documento_id,))


def salvar_projeto_portal(projeto_id: int, visivel: bool, etapa: str, previsao: str | None,
                          recado: str, validade_ate: str | None) -> None:
    antes = ler("SELECT etapa FROM projeto_portal WHERE projeto_id = ?", (projeto_id,))
    etapa_antiga = antes["etapa"].iloc[0] if not antes.empty else None
    try:  # mudança de etapa vira item da linha do tempo
        import linha_tempo
        if etapa_antiga is not None or etapa != "Em execução":
            linha_tempo.registrar_etapa(projeto_id, etapa_antiga, etapa)
    except Exception:  # noqa: BLE001
        pass
    executar("INSERT OR REPLACE INTO projeto_portal (projeto_id, visivel, etapa, previsao, recado, validade_ate, "
             "atualizado_em) VALUES (?, ?, ?, ?, ?, ?, ?)",
             (projeto_id, 1 if visivel else 0, etapa, previsao, recado.strip(), validade_ate, agora()))


def vencimentos(dias: int = 120) -> pd.DataFrame:
    """Laudos vencidos ou que vencem nos próximos `dias` (oportunidades de renovação)."""
    limite = (date.today() + timedelta(days=dias)).isoformat()
    return ler("SELECT p.id, p.cliente, p.descricao, p.tipo_servico, pp.validade_ate FROM projeto_portal pp "
               "JOIN projetos p ON p.id = pp.projeto_id WHERE pp.validade_ate IS NOT NULL AND pp.validade_ate != '' "
               "AND pp.validade_ate <= ? ORDER BY pp.validade_ate", (limite,))


def renomear_cliente(antigo: str, novo: str) -> None:
    """Mantém os acessos e pedidos do portal quando um cliente muda de nome no sistema."""
    with banco.conectar() as con:
        con.execute("UPDATE OR IGNORE portal_acessos SET cliente = ? WHERE cliente = ?", (novo, antigo))
        con.execute("UPDATE solicitacoes SET cliente = ? WHERE cliente = ?", (novo, antigo))
    try:  # pastas do Google Drive ligadas a esse cliente
        with banco.conectar() as con:
            con.execute("UPDATE drive_pastas SET cliente = ? WHERE cliente = ?", (novo, antigo))
            con.execute("UPDATE drive_arquivos SET cliente = ? WHERE cliente = ?", (novo, antigo))
    except Exception:  # noqa: BLE001 — tabelas ainda não criadas
        pass
