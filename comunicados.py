"""
comunicados.py — Mural de comunicados e Perguntas frequentes do Portal do Cliente.

Comunicados: você escreve no sistema (🌐 Portal do cliente → 📢 Comunicados e ajuda), escolhe o período e para
quem (todos ou clientes escolhidos). No portal o comunicado aparece no topo até o cliente tocar em "Entendi" e
fica guardado no botão ❓ Ajuda. Opcional: aviso no celular e e-mail.

Perguntas frequentes: lista editável (pergunta + resposta). Começa com um modelo para você revisar.
Também é usada pelo assistente do portal.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime

import pandas as pd

import banco

SCHEMA = """
CREATE TABLE IF NOT EXISTS comunicados (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    titulo     TEXT NOT NULL,
    texto      TEXT,
    inicio     TEXT,
    fim        TEXT,
    clientes   TEXT,              -- vazio = todos; senão JSON com a lista de clientes
    ativo      INTEGER DEFAULT 1,
    criado_em  TEXT
);
CREATE TABLE IF NOT EXISTS comunicados_lidos (
    comunicado_id  INTEGER NOT NULL,
    email          TEXT NOT NULL,
    lido_em        TEXT,
    PRIMARY KEY (comunicado_id, email)
);
"""

# Modelo inicial — revise os textos em 🌐 Portal do cliente → 📢 Comunicados e ajuda.
FAQ_PADRAO = [
    ("O que é SPDA?",
     "É o Sistema de Proteção contra Descargas Atmosféricas — o \"para-raios\" completo: captação no topo, "
     "descidas, aterramento e as ligações (equipotencialização) que levam a corrente do raio para a terra com "
     "segurança. No Brasil ele segue a ABNT NBR 5419."),
    ("Por que o laudo tem validade?",
     "Porque o sistema se desgasta com o tempo (corrosão, conexões soltas, reformas, novas antenas e equipamentos "
     "no telhado). A norma pede inspeções periódicas; o intervalo depende do tipo e do uso da edificação e vem "
     "indicado no seu laudo. Veja a data no botão 📅 Vencimentos — avisamos antes de vencer."),
    ("Preciso de nova inspeção depois de um raio ou de uma reforma?",
     "Sim, é recomendado inspecionar depois que a edificação é atingida por um raio e depois de reformas, "
     "ampliações ou instalação de equipamentos na cobertura. Peça pelo botão ✉️ Solicitar serviço."),
    ("O que é a ART?",
     "A Anotação de Responsabilidade Técnica é o registro no CREA que identifica o engenheiro responsável pelo "
     "serviço. Ela acompanha o laudo e fica disponível no botão 📄 Documentos."),
    ("O laudo apontou não conformidades. E agora?",
     "Elas são os pontos que precisam de correção, com a prioridade de cada um. Podemos enviar o orçamento da "
     "adequação: peça pelo botão ✉️ Solicitar serviço. Depois da correção, o sistema pode ser reinspecionado."),
    ("Quem pode fazer o laudo de SPDA?",
     "Um profissional legalmente habilitado (engenheiro registrado no CREA), com emissão de ART."),
    ("Como mando o laudo para a seguradora, bombeiros ou administradora?",
     "No botão 📄 Documentos, toque em Ver para conferir e em Baixar (ou Baixar todos em ZIP) para enviar o arquivo."),
    ("Como recebo os avisos no celular?",
     "Instale o portal no celular (botão Instalar ou, no iPhone, Compartilhar → Adicionar à Tela de Início), "
     "abra pelo ícone e toque em Ativar avisos."),
    ("Como peço um orçamento ou uma visita?",
     "Pelo botão ✉️ Solicitar serviço. Você acompanha a resposta em 🗂️ Minhas solicitações."),
]


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def _df(sql: str, params: tuple = ()) -> pd.DataFrame:
    with banco.conectar() as con:
        cur = con.execute(sql, params)
        cols = [c[0] for c in cur.description] if cur.description else []
        return pd.DataFrame(cur.fetchall(), columns=cols)


# -----------------------------------------------------------------------------
# Comunicados
# -----------------------------------------------------------------------------
def criar(titulo: str, texto: str, inicio: date, fim: date | None, clientes: list[str] | None) -> int:
    preparar()
    with banco.conectar() as con:
        cur = con.execute("INSERT INTO comunicados (titulo, texto, inicio, fim, clientes, ativo, criado_em) "
                          "VALUES (?, ?, ?, ?, ?, 1, ?)",
                          (titulo.strip(), texto.strip(), inicio.isoformat(), fim.isoformat() if fim else None,
                           json.dumps(clientes, ensure_ascii=False) if clientes else None, _agora()))
        return int(cur.lastrowid)


def encerrar(cid: int) -> None:
    with banco.conectar() as con:
        con.execute("UPDATE comunicados SET ativo = 0 WHERE id = ?", (int(cid),))


def apagar(cid: int) -> None:
    with banco.conectar() as con:
        con.execute("DELETE FROM comunicados_lidos WHERE comunicado_id = ?", (int(cid),))
        con.execute("DELETE FROM comunicados WHERE id = ?", (int(cid),))


def _publico(clientes_json) -> list[str] | None:
    if not clientes_json:
        return None
    try:
        return json.loads(clientes_json)
    except (TypeError, ValueError):
        return None


def todos() -> pd.DataFrame:
    preparar()
    df = _df("SELECT c.*, (SELECT COUNT(*) FROM comunicados_lidos l WHERE l.comunicado_id = c.id) AS lidos "
             "FROM comunicados c ORDER BY c.id DESC")
    return df


def do_cliente(cliente: str, email: str, so_novos: bool = False, so_vigentes: bool = True) -> pd.DataFrame:
    """Comunicados que valem para o cliente. so_novos: só os que este e-mail ainda não marcou como lidos."""
    preparar()
    hoje = date.today().isoformat()
    df = _df("SELECT c.id, c.titulo, c.texto, c.inicio, c.fim, c.clientes, c.ativo, "
             "(SELECT 1 FROM comunicados_lidos l WHERE l.comunicado_id = c.id AND l.email = ?) AS lido "
             "FROM comunicados c WHERE c.inicio <= ? ORDER BY c.inicio DESC, c.id DESC", (email, hoje))
    if df.empty:
        return df
    df = df[df["clientes"].map(lambda j: (_publico(j) is None) or (cliente in _publico(j)))]
    if so_vigentes:
        df = df[(df["ativo"] == 1) & (df["fim"].isna() | (df["fim"].fillna("") >= hoje))]
    if so_novos:
        df = df[df["lido"].isna()]
    return df


def marcar_lido(cid: int, email: str) -> None:
    preparar()
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO comunicados_lidos (comunicado_id, email, lido_em) VALUES (?, ?, ?)",
                    (int(cid), email, _agora()))


def clientes_do_publico(clientes: list[str] | None) -> list[str]:
    """Clientes com acesso ativo ao portal que recebem o comunicado."""
    df = _df("SELECT DISTINCT cliente FROM portal_acessos WHERE ativo = 1")
    lista = df["cliente"].tolist() if not df.empty else []
    return [c for c in lista if not clientes or c in clientes]


# -----------------------------------------------------------------------------
# Perguntas frequentes
# -----------------------------------------------------------------------------
def faq() -> list[tuple[str, str]]:
    try:
        with banco.conectar() as con:
            con.execute("CREATE TABLE IF NOT EXISTS config (chave TEXT PRIMARY KEY, valor TEXT)")
            r = con.execute("SELECT valor FROM config WHERE chave = 'portal_faq'").fetchone()
        if r and r[0]:
            itens = json.loads(r[0])
            return [(i["pergunta"], i["resposta"]) for i in itens if i.get("pergunta") and i.get("resposta")]
    except Exception:  # noqa: BLE001
        pass
    return list(FAQ_PADRAO)


def salvar_faq(itens: list[tuple[str, str]] | None) -> None:
    """None volta para o modelo padrão."""
    with banco.conectar() as con:
        con.execute("CREATE TABLE IF NOT EXISTS config (chave TEXT PRIMARY KEY, valor TEXT)")
        if itens is None:
            con.execute("DELETE FROM config WHERE chave = 'portal_faq'")
        else:
            con.execute("INSERT OR REPLACE INTO config (chave, valor) VALUES ('portal_faq', ?)",
                        (json.dumps([{"pergunta": p.strip(), "resposta": r.strip()} for p, r in itens
                                     if p and r and p.strip() and r.strip()], ensure_ascii=False),))


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


_VAZIAS = {"o", "a", "os", "as", "de", "do", "da", "dos", "das", "e", "que", "um", "uma", "para", "por", "com",
           "no", "na", "nos", "nas", "eu", "meu", "minha", "se", "como", "qual", "quais", "e", "ou", "ao", "em",
           "preciso", "pode", "posso", "voces", "sobre", "isso", "esse", "essa"}


def _palavras(t: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z0-9]{3,}", _norm(t)) if w not in _VAZIAS}


def buscar(texto: str, itens: list[tuple[str, str]] | None = None) -> list[tuple[str, str]]:
    itens = itens if itens is not None else faq()
    q = _palavras(texto)
    if not q:
        return itens
    pont = []
    for p, r in itens:
        n = len(q & _palavras(p)) * 2 + len(q & _palavras(r))
        if n:
            pont.append((n, p, r))
    return [(p, r) for _n, p, r in sorted(pont, key=lambda x: -x[0])]


def melhor_resposta(pergunta: str) -> str | None:
    """Para o assistente: resposta da FAQ quando a pergunta bate bem com uma pergunta da lista."""
    q = _palavras(pergunta)
    if len(q) < 1:
        return None
    melhor, nota = None, 0.0
    for p, r in faq():
        pp = _palavras(p)
        if not pp:
            continue
        comum = len(q & pp)
        n = comum / max(len(pp), 1)
        if comum >= 1 and n > nota:
            melhor, nota = (p, r), n
    if melhor and nota >= 0.5:
        return melhor[1]
    return None


# -----------------------------------------------------------------------------
# WhatsApp da empresa (botão no portal)
# -----------------------------------------------------------------------------
def whatsapp() -> str:
    try:
        with banco.conectar() as con:
            r = con.execute("SELECT valor FROM config WHERE chave = 'portal_whatsapp'").fetchone()
        return r[0] if r and r[0] else ""
    except Exception:  # noqa: BLE001
        return ""


def salvar_whatsapp(numero: str) -> None:
    with banco.conectar() as con:
        con.execute("CREATE TABLE IF NOT EXISTS config (chave TEXT PRIMARY KEY, valor TEXT)")
        con.execute("INSERT OR REPLACE INTO config (chave, valor) VALUES ('portal_whatsapp', ?)",
                    ("".join(ch for ch in numero if ch.isdigit()),))
