"""
banco.py — Conexão única com o banco de dados do Sistema Superposição.

• No PC, sem configuração: usa o arquivo local superposicao.db (como sempre foi).
• Com TURSO_DATABASE_URL e TURSO_AUTH_TOKEN configurados (Streamlit Cloud ou PC):
  usa o banco na nuvem (Turso / libSQL), que entende os mesmos comandos do SQLite.

As credenciais vêm de variáveis de ambiente ou de st.secrets
(.streamlit/secrets.toml no PC, "Secrets" no Streamlit Cloud).
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import time
import warnings
from datetime import datetime

# pandas avisa ao ler pela conexão da nuvem (compatível com sqlite3); o aviso não se aplica aqui
warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy")

PASTA = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(PASTA, "superposicao.db")

_local = threading.local()


# =============================================================================
# CONFIGURAÇÃO
# =============================================================================
def _carregar_bloco_segredos() -> None:
    """Robôs do GitHub: aceita UM Secret chamado SEGREDOS com o bloco inteiro dos Secrets do Streamlit
    (linhas NOME = "valor"). Cada linha vira uma variável, sem apagar as que já vieram separadas."""
    bloco = os.environ.get("SEGREDOS", "")
    if not bloco.strip():
        return
    valores: dict = {}
    try:
        import tomllib
        valores = {k: v for k, v in tomllib.loads(bloco).items() if isinstance(v, (str, int, float))}
    except Exception:  # noqa: BLE001 — bloco com alguma linha fora do padrão: lê linha a linha
        import re as _re
        atual, partes = None, []
        for linha in bloco.splitlines() + ["FIM__ = x"]:
            m = _re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", linha)
            if m:
                if atual:
                    valores[atual] = "".join(partes)
                atual, partes = m.group(1), [m.group(2).strip()]
            elif atual and linha.strip():
                partes.append(linha.strip())     # valor que quebrou de linha (token longo)
        valores.pop("FIM__", None)
    for k, v in valores.items():
        v = str(v).strip().strip('"').strip("'").strip()
        if v and not os.environ.get(k):
            os.environ[k] = v


_carregar_bloco_segredos()


def _segredo(nome: str) -> str | None:
    v = os.environ.get(nome)
    if v:
        return v
    try:
        import streamlit as st
        v = st.secrets.get(nome)
        if v and not hasattr(v, "keys"):
            return str(v)
        # linha colada no fim do bloco, depois de um [cabeçalho]: fica dentro da seção — procura lá também
        for _k, sec in st.secrets.items():
            if hasattr(sec, "get"):
                v2 = sec.get(nome)
                if v2 and not hasattr(v2, "keys"):
                    return str(v2)
        return None
    except Exception:  # sem secrets.toml
        return None


def credenciais() -> tuple[str | None, str | None]:
    return _segredo("TURSO_DATABASE_URL"), _segredo("TURSO_AUTH_TOKEN")


def na_nuvem() -> bool:
    return bool(credenciais()[0])


def descricao() -> str:
    return "banco na nuvem (Turso)" if na_nuvem() else os.path.basename(DB_PATH)


# =============================================================================
# CONEXÃO
# =============================================================================
# -----------------------------------------------------------------------------
# Memória rápida (só na nuvem): evita repetir pela internet o que já foi lido.
# Qualquer gravação apaga a memória; ela também vence sozinha depois de VALIDADE s.
# -----------------------------------------------------------------------------
VALIDADE = 180
VALIDADE_CURTA = 20   # segundos, para as tabelas que o Portal do Cliente também grava
_memoria: dict = {}
_feitos: set = set()
_trava = threading.Lock()


def limpar_memoria(tabela: str | None = None) -> None:
    """Esquece as leituras guardadas (botão "Atualizar dados" e após gravações).
    Com `tabela`, esquece só as leituras que usam essa tabela — o resto continua rápido."""
    with _trava:
        if not tabela:
            _memoria.clear()
            return
        t = tabela.upper()
        for k in [k for k in _memoria if t in k[0].upper()]:
            _memoria.pop(k, None)


_RE_TABELA_ESCRITA = __import__("re").compile(
    r"^\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM)\s+[\"'`\[]?(\w+)",
    __import__("re").IGNORECASE)


def _sem_comentarios(sql: str) -> str:
    return "\n".join(l.split("--")[0] for l in str(sql).splitlines())


def _tabela_escrita(sql: str) -> str | None:
    m = _RE_TABELA_ESCRITA.match(sql or "")
    return m.group(1) if m else None


def _chave_params(params) -> tuple:
    if params is None:
        return ()
    if isinstance(params, dict):
        return tuple(sorted(params.items()))
    return tuple(params)


class _Resultado:
    """Resultado no formato do sqlite3 (pode ser percorrido com for)."""

    def __init__(self, descricao=None, linhas=None, lastrowid=None, rowcount=-1):
        self.description = descricao
        self._linhas = list(linhas or [])
        self.lastrowid = lastrowid
        self.rowcount = rowcount
        self._pos = 0

    def __iter__(self):
        resto = self._linhas[self._pos:]
        self._pos = len(self._linhas)
        return iter(resto)

    def fetchone(self):
        if self._pos < len(self._linhas):
            self._pos += 1
            return self._linhas[self._pos - 1]
        return None

    def fetchall(self):
        resto = self._linhas[self._pos:]
        self._pos = len(self._linhas)
        return resto

    def fetchmany(self, n=1):
        resto = self._linhas[self._pos:self._pos + n]
        self._pos += len(resto)
        return resto

    def close(self):
        pass


_Vazio = _Resultado  # compatibilidade


def _rodar(raw, sql, params=None) -> _Resultado:
    """Executa um comando na nuvem, usando a memória rápida quando possível."""
    norm = " ".join(str(sql).split())
    sqlu = norm.upper()
    if sqlu.startswith("PRAGMA FOREIGN_KEYS"):
        return _Resultado()  # configuração só do arquivo local
    if sqlu.startswith("PRAGMA TABLE_INFO("):  # lista de colunas no formato do sqlite3
        tabela = norm[len("PRAGMA TABLE_INFO("):].rstrip(") ;").strip("'\"")
        return _Resultado(linhas=[(i, c, "", 0, None, 0) for i, c in enumerate(_colunas_raw(raw, tabela))])

    args = (sql,) if params is None else (sql, params)
    chave = (norm, _chave_params(params))

    # Tabelas compartilhadas com o Portal do Cliente (outro app) e arquivos grandes: sempre direto no banco
    sem_memoria = any(t in sqlu for t in ("DOCUMENTOS", "PORTAL_", "PROJETO_PORTAL", "SOLICITACOES", "DRIVE_", "AGENDA",
                                         "PROJETO_EVENTOS", "PUSH_", "LGPD_", "COMUNICADOS",
                                         "ALERTAS_TEMPO"))

    if sqlu.startswith(("SELECT", "WITH")):  # leitura: memória rápida
        # tabelas que o portal também grava: memória curta (o que o cliente mandar aparece em segundos)
        validade = VALIDADE_CURTA if sem_memoria else VALIDADE
        agora = time.monotonic()
        with _trava:
            guardado = _memoria.get(chave)
        if guardado and agora - guardado[0] < validade:
            return _Resultado(guardado[1], guardado[2])
        cur = raw.execute(*args)
        desc, linhas = cur.description, [tuple(r) for r in cur.fetchall()]
        with _trava:
            _memoria[chave] = (agora, desc, linhas)
        return _Resultado(desc, linhas)

    idempotente = sqlu.startswith(("CREATE TABLE IF NOT EXISTS", "CREATE INDEX IF NOT EXISTS",
                                   "CREATE UNIQUE INDEX IF NOT EXISTS", "INSERT OR IGNORE"))
    if idempotente and chave in _feitos:
        return _Resultado(rowcount=0)  # já garantido nesta sessão do servidor

    cur = raw.execute(*args)
    try:
        linhas = [tuple(r) for r in cur.fetchall()] if cur.description else []
    except Exception:
        linhas = []
    res = _Resultado(cur.description, linhas, getattr(cur, "lastrowid", None), getattr(cur, "rowcount", -1))
    limpar_memoria(_tabela_escrita(norm))   # só as leituras da tabela alterada (ou tudo, se não souber qual)
    if idempotente:
        _feitos.add(chave)
    elif sqlu.startswith(("DROP", "ALTER")):
        _feitos.clear()
    return res


def _colunas_raw(raw, tabela: str) -> list[str]:
    try:
        r = _rodar(raw, f'SELECT * FROM "{tabela}" LIMIT 0')
        return [d[0] for d in (r.description or [])]
    except Exception:  # tabela não existe
        return []


def colunas(con, tabela: str) -> list[str]:
    """Nomes das colunas de uma tabela (funciona no arquivo local e na nuvem)."""
    if isinstance(con, _Conexao):
        return _colunas_raw(con._con, tabela)
    try:
        cur = con.execute(f'SELECT * FROM "{tabela}" LIMIT 0')
        return [d[0] for d in (cur.description or [])]
    except Exception:
        return []


class _Cursor:
    """Cursor da nuvem compatível com sqlite3 (usado pelo pandas)."""

    def __init__(self, raw):
        self._raw = raw
        self._res = _Resultado()

    def execute(self, sql, params=None):
        self._res = _rodar(self._raw, sql, params)
        return self

    def executemany(self, sql, seq):
        self._raw.executemany(sql, seq)
        limpar_memoria()
        self._res = _Resultado()
        return self

    def __getattr__(self, nome):
        return getattr(self._res, nome)

    def __iter__(self):
        return iter(self._res)

    def close(self):
        pass


class _Conexao:
    """Envolve a conexão da nuvem para que o código antigo funcione sem mudanças:
    `with conectar() as con:` grava ao sair, e `close()` não derruba a conexão,
    que é reaproveitada (cada abertura na nuvem custa uma ida e volta pela internet)."""

    def __init__(self, con):
        self._con = con

    def __getattr__(self, nome):
        return getattr(self._con, nome)

    def execute(self, sql, params=None):
        return _rodar(self._con, sql, params)

    def executemany(self, sql, seq):
        self._con.executemany(sql, seq)
        limpar_memoria()
        return _Resultado()

    def executescript(self, script):
        chave = ("SCRIPT", " ".join(str(script).split()))
        if chave in _feitos:
            return _Resultado()
        self._con.executescript(script)
        so_criar = all(c.strip().upper().startswith(("CREATE TABLE IF NOT EXISTS", "CREATE INDEX IF NOT EXISTS",
                                                      "CREATE UNIQUE INDEX IF NOT EXISTS"))
                       for c in _sem_comentarios(script).split(";") if c.strip())
        if not so_criar:   # só criar tabelas que faltam não muda os dados: mantém as leituras guardadas
            limpar_memoria()
        _feitos.add(chave)
        return _Resultado()

    def cursor(self):
        return _Cursor(self._con)

    def __enter__(self):
        return self

    def __exit__(self, tipo, *_):
        if tipo is None:
            self._con.commit()
        else:
            try:
                self._con.rollback()
            except Exception:
                pass
        return False

    def close(self):
        try:
            self._con.commit()
        except Exception:
            pass


def _abrir_nuvem():
    import libsql
    url, token = credenciais()
    return libsql.connect(database=url, auth_token=token or "")


def conectar():
    """Devolve uma conexão compatível com sqlite3 (local ou nuvem)."""
    if not na_nuvem():
        con = sqlite3.connect(DB_PATH)
        con.execute("PRAGMA foreign_keys = ON")
        return con
    con = getattr(_local, "con", None)
    if con is not None and time.monotonic() - getattr(_local, "conferida", 0) > VALIDADE:
        try:  # confere a conexão no máximo uma vez por minuto
            con.execute("SELECT 1").fetchone()
            _local.conferida = time.monotonic()
        except Exception:  # conexão caiu: abre outra
            con = None
    if con is None:
        con = _abrir_nuvem()
        _local.con = con
        _local.conferida = time.monotonic()
    return _Conexao(con)


def existe_banco() -> bool:
    return na_nuvem() or os.path.exists(DB_PATH)


# =============================================================================
# CÓPIAS DE SEGURANÇA
# =============================================================================
def _tabelas(con) -> list[str]:
    return [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
        "AND name != 'backups' ORDER BY name").fetchall()]


def copia_de_seguranca(motivo: str = "") -> str:
    """Antes de uma exclusão em massa. No PC: copia o arquivo para backup/.
    Na nuvem: guarda uma foto de todas as tabelas na tabela `backups` do próprio banco."""
    carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
    if not na_nuvem():
        pasta = os.path.join(PASTA, "backup")
        os.makedirs(pasta, exist_ok=True)
        nome = f"superposicao_{motivo or 'copia'}_{carimbo}.db"
        with sqlite3.connect(DB_PATH) as origem, sqlite3.connect(os.path.join(pasta, nome)) as destino:
            origem.backup(destino)
        return f"backup/{nome}"
    with conectar() as con:
        con.execute("CREATE TABLE IF NOT EXISTS backups (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "quando TEXT, motivo TEXT, dados TEXT)")
        foto = {}
        for t in _tabelas(con):
            cur = con.execute(f'SELECT * FROM "{t}"')
            cols = [c[0] for c in cur.description]
            foto[t] = {"colunas": cols, "linhas": [list(r) for r in cur.fetchall()]}
        con.execute("INSERT INTO backups (quando, motivo, dados) VALUES (?, ?, ?)",
                    (carimbo, motivo, json.dumps(foto, ensure_ascii=False, default=str)))
    return f"cópia nº {carimbo} guardada no banco"


def exportar_arquivo() -> bytes:
    """Gera um arquivo .db (SQLite) com todos os dados atuais, para baixar e guardar."""
    if not na_nuvem():
        with open(DB_PATH, "rb") as f:
            return f.read()
    with tempfile.TemporaryDirectory() as tmp:
        caminho = os.path.join(tmp, "superposicao.db")
        destino = sqlite3.connect(caminho)
        with conectar() as con:
            for (sql,) in con.execute("SELECT sql FROM sqlite_master WHERE type='table' "
                                      "AND name NOT LIKE 'sqlite_%' AND name != 'backups'").fetchall():
                destino.execute(sql)
            for t in _tabelas(con):
                cur = con.execute(f'SELECT * FROM "{t}"')
                linhas = cur.fetchall()
                if linhas:
                    marcas = ", ".join("?" * len(linhas[0]))
                    destino.executemany(f'INSERT INTO "{t}" VALUES ({marcas})', [tuple(r) for r in linhas])
        destino.commit()
        destino.close()
        with open(caminho, "rb") as f:
            return f.read()


def importar_arquivo(dados: bytes) -> dict[str, int]:
    """Copia todas as tabelas de um arquivo superposicao.db para o banco atual (nuvem).
    Tabelas que já existirem no destino são substituídas."""
    with tempfile.TemporaryDirectory() as tmp:
        caminho = os.path.join(tmp, "origem.db")
        with open(caminho, "wb") as f:
            f.write(dados)
        origem = sqlite3.connect(caminho)
        tabelas = origem.execute("SELECT name, sql FROM sqlite_master WHERE type='table' "
                                 "AND name NOT LIKE 'sqlite_%' AND name != 'backups'").fetchall()
        ordem = {"projetos": 0, "receitas": 2, "custos": 2}
        tabelas.sort(key=lambda t: ordem.get(t[0], 1))
        dependentes = [t for t in tabelas if t[0] in ("receitas", "custos")]
        resumo = {}
        with conectar() as con:
            for nome, _ in reversed(dependentes):  # apaga primeiro quem aponta para projetos
                con.execute(f'DROP TABLE IF EXISTS "{nome}"')
            for nome, sql in tabelas:
                con.execute(f'DROP TABLE IF EXISTS "{nome}"')
                con.execute(sql)
                linhas = origem.execute(f'SELECT * FROM "{nome}"').fetchall()
                if linhas:
                    marcas = ", ".join("?" * len(linhas[0]))
                    for i in range(0, len(linhas), 200):
                        con.executemany(f'INSERT INTO "{nome}" VALUES ({marcas})', linhas[i:i + 200])
                resumo[nome] = len(linhas)
        origem.close()
    limpar_memoria()
    _feitos.clear()
    return resumo


_conexao_ok_em = 0.0


def testar_conexao() -> tuple[bool, str]:
    """Confere se o banco responde. Devolve (ok, mensagem de erro)."""
    global _conexao_ok_em
    if time.monotonic() - _conexao_ok_em < VALIDADE:   # já respondeu há pouco: não gasta uma ida ao banco
        return True, ""
    try:
        con = conectar()
        (con._con if isinstance(con, _Conexao) else con).execute("SELECT 1").fetchone()
        _conexao_ok_em = time.monotonic()
        return True, ""
    except Exception as e:  # noqa: BLE001
        _local.con = None
        return False, f"{type(e).__name__}: {e}"


def banco_vazio() -> bool:
    with conectar() as con:
        existe = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='projetos'").fetchone()[0]
        if not existe:
            return True
        return con.execute("SELECT COUNT(*) FROM projetos").fetchone()[0] == 0


# =============================================================================
# SENHA DE ACESSO (só quando SENHA_ACESSO estiver configurada)
# =============================================================================
def exigir_senha() -> bool:
    """Mostra a tela de senha e devolve True quando liberado."""
    import hmac

    import streamlit as st
    senha = _segredo("SENHA_ACESSO")
    if not senha or st.session_state.get("_acesso_ok"):
        return True
    st.markdown("## ⚡ Superposição Engenharia")
    st.caption("Sistema de gestão — acesso restrito")
    with st.form("login"):
        digitada = st.text_input("Senha", type="password")
        if st.form_submit_button("Entrar", type="primary"):
            if hmac.compare_digest(digitada, senha):
                st.session_state["_acesso_ok"] = True
                st.rerun()
            st.error("Senha incorreta.")
    return False
