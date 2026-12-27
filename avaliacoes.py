"""
avaliacoes.py — Pedido de avaliação no Google depois do serviço concluído.

* O link de avaliação da empresa (Perfil da Empresa no Google → "Pedir avaliações") fica salvo
  no sistema (🌐 Portal do cliente → ⭐ Avaliações).
* Todo dia o robô de avisos (avisos_vencimento.py) manda o pedido para os contatos liberados no
  portal dos clientes com serviço concluído desde que o recurso foi ligado — uma vez por serviço,
  e no máximo um pedido por cliente a cada 180 dias.
* Os serviços que já estavam concluídos quando você ligou o recurso não recebem nada automático
  (dá para mandar à mão, cliente por cliente).
* O pedido vai para todos os clientes, sem filtrar por satisfação: o Google não permite pedir
  avaliação só para quem gostou.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from html import escape

import pandas as pd

import banco

INTERVALO_CLIENTE = 180

SCHEMA = """
CREATE TABLE IF NOT EXISTS avaliacoes_pedidos (
    projeto_id  INTEGER PRIMARY KEY,
    cliente     TEXT,
    situacao    TEXT,
    emails      TEXT,
    enviado_em  TEXT
);
"""


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def _config(chave: str, padrao: str = "") -> str:
    try:
        with banco.conectar() as con:
            r = con.execute("SELECT valor FROM config WHERE chave = ?", (chave,)).fetchone()
        return r[0] if r and r[0] else padrao
    except Exception:  # noqa: BLE001
        return padrao


def link() -> str:
    return _config("google_avaliacao_url").strip()


def ligado() -> bool:
    return bool(link()) and _config("aval_auto", "1") == "1"


def salvar_link(url: str, automatico: bool) -> None:
    """Salva o link. Na primeira vez, marca os serviços já concluídos como 'anteriores' (sem envio automático)."""
    preparar()
    primeira = not link()
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO config (chave, valor) VALUES ('google_avaliacao_url', ?)", (url.strip(),))
        con.execute("INSERT OR REPLACE INTO config (chave, valor) VALUES ('aval_auto', ?)", ("1" if automatico else "0",))
        if primeira and url.strip():
            con.execute("INSERT OR IGNORE INTO avaliacoes_pedidos (projeto_id, cliente, situacao, enviado_em) "
                        "SELECT id, cliente, 'anterior', ? FROM projetos WHERE status = 'Concluído'",
                        (datetime.now().isoformat(timespec="seconds"),))


def _contatos(cliente: str) -> list[str]:
    """Contatos ativos do cliente, menos quem pediu para não receber e-mails opcionais (LGPD)."""
    with banco.conectar() as con:
        emails = [r[0] for r in con.execute("SELECT email FROM portal_acessos WHERE cliente = ? AND ativo = 1",
                                            (cliente,)).fetchall()]
    try:
        import lgpd
        emails = [e for e in emails if not lgpd.sem_opcionais(e)]
    except Exception:  # noqa: BLE001
        pass
    return emails


def situacao() -> pd.DataFrame:
    preparar()
    with banco.conectar() as con:
        return pd.read_sql_query("""
            SELECT p.id, p.cliente, p.descricao, p.tipo_servico, a.situacao, a.enviado_em, a.emails
            FROM projetos p LEFT JOIN avaliacoes_pedidos a ON a.projeto_id = p.id
            WHERE p.status = 'Concluído' ORDER BY a.enviado_em IS NOT NULL, p.id DESC""", con)


def _texto(cliente: str, url: str) -> tuple[str, str, str]:
    assunto = "Como foi o nosso serviço? — Superposição Engenharia"
    texto = (f"Olá,\n\nObrigado por confiar na Superposição Engenharia para o serviço em {cliente}.\n\n"
             "Se puder, conte como foi a sua experiência numa avaliação no Google — leva menos de um minuto e "
             f"ajuda muito outras empresas e condomínios a nos encontrar:\n{url}\n\n"
             "E se algo não saiu como esperado, responda este e-mail: queremos saber para melhorar.\n\n"
             "Superposição Engenharia")
    html = f"""<div style="font-family:Arial,sans-serif;color:#14233F;max-width:560px">
<p>Olá,</p><p>Obrigado por confiar na <b>Superposição Engenharia</b> para o serviço em <b>{escape(cliente)}</b>.</p>
<p>Se puder, conte como foi a sua experiência numa avaliação no Google — leva menos de um minuto e ajuda muito
outras empresas e condomínios a nos encontrar.</p>
<p style="margin:24px 0"><a href="{escape(url)}" style="background:#C62A36;color:#fff;padding:12px 22px;border-radius:8px;
text-decoration:none;font-weight:bold">⭐ Avaliar no Google</a></p>
<p style="color:#4A5468;font-size:13px">E se algo não saiu como esperado, responda este e-mail: queremos saber para melhorar.</p>
<p>Superposição Engenharia</p></div>"""
    return assunto, texto, html


def enviar(projeto_id: int, manual: bool = False) -> str:
    """Manda o pedido para os contatos do cliente deste projeto."""
    import email_envio
    preparar()
    url = link()
    if not url:
        return "Link de avaliação não cadastrado."
    with banco.conectar() as con:
        r = con.execute("SELECT cliente FROM projetos WHERE id = ?", (int(projeto_id),)).fetchone()
    if not r:
        return "Projeto não encontrado."
    cliente = r[0]
    emails = _contatos(cliente)
    if not emails:
        situ, msg = "sem contato", f"{cliente}: sem e-mail liberado no portal."
    else:
        assunto, texto, html = _texto(cliente, url)
        for e in emails:
            email_envio.enviar(e, assunto, texto, html)
        situ, msg = ("enviado (manual)" if manual else "enviado"), f"{cliente}: pedido enviado para {', '.join(emails)}."
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO avaliacoes_pedidos (projeto_id, cliente, situacao, emails, enviado_em) "
                    "VALUES (?, ?, ?, ?, ?)", (int(projeto_id), cliente, situ, ", ".join(emails),
                                               datetime.now().isoformat(timespec="seconds")))
    return msg


def enviar_pendentes() -> list[str]:
    """Usado pelo robô diário: serviços concluídos ainda sem pedido (respeitando 180 dias por cliente)."""
    if not ligado():
        return []
    preparar()
    df = situacao()
    pend = df[df["situacao"].isna()]
    limite = (date.today() - timedelta(days=INTERVALO_CLIENTE)).isoformat()
    recentes = set(df[(df["situacao"].fillna("").str.startswith("enviado")) &
                      (df["enviado_em"].fillna("") >= limite)]["cliente"])
    feitos = []
    for r in pend.itertuples():
        if r.cliente in recentes:
            with banco.conectar() as con:
                con.execute("INSERT OR REPLACE INTO avaliacoes_pedidos (projeto_id, cliente, situacao, enviado_em) "
                            "VALUES (?, ?, 'pulado (pedido recente)', ?)",
                            (int(r.id), r.cliente, datetime.now().isoformat(timespec="seconds")))
            continue
        msg = enviar(int(r.id))
        feitos.append(msg)
        if "enviado" in msg:
            recentes.add(r.cliente)
    return feitos
