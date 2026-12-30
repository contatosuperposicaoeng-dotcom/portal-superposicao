"""
boletim.py — Boletim Técnico mensal por e-mail para os clientes (newsletter técnica).

Como funciona
* Cada mês já vem com um tema técnico pronto (TEMAS, de janeiro a dezembro). Você revisa/edita o texto em
  🌐 Portal do cliente → 📰 Boletim técnico, manda um teste para o contato@ e clica em "Aprovar e agendar".
* O robô diário (avisos.yml) envia a edição aprovada a partir do dia escolhido, uma vez para cada e-mail
  liberado no portal (todos os clientes, todos os anos). Também dá para enviar na hora pelo botão.
* Cada e-mail é personalizado: além do tema, mostra a situação daquele cliente (validade dos laudos,
  pendências abertas) e o botão para o portal.
* Quem não quiser receber: responde "SAIR" (você marca em "Não recebem") ou desmarca no próprio portal
  (🔔 Avisos no celular → "Receber o boletim técnico").

Sem streamlit no topo: o robô do GitHub usa este arquivo.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from html import escape

import banco

SCHEMA = """
CREATE TABLE IF NOT EXISTS boletim_edicoes (
    mes          TEXT PRIMARY KEY,          -- AAAA-MM
    titulo       TEXT,
    texto        TEXT,
    dia_envio    INTEGER DEFAULT 5,
    aprovado_em  TEXT,
    criado_em    TEXT
);
CREATE TABLE IF NOT EXISTS boletim_envios (
    mes        TEXT,
    email      TEXT,
    cliente    TEXT,
    enviado_em TEXT,
    erro       TEXT,
    PRIMARY KEY (mes, email)
);
CREATE TABLE IF NOT EXISTS boletim_optout (
    email      TEXT PRIMARY KEY,
    saiu_em    TEXT,
    origem     TEXT
);
"""

MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
         "novembro", "dezembro"]

# Temas do ano (um por mês). Linguagem simples, sem valores-limite: o que vale para cada prédio está no laudo.
TEMAS: dict[int, tuple[str, str]] = {
    1: ("Verão é temporada de raios: seu prédio está protegido?",
        "Os meses de verão concentram as tempestades com descargas atmosféricas. O SPDA (para-raios) só protege de "
        "verdade se estiver completo e em bom estado: captores no lugar, descidas presas, conexões sem corrosão e "
        "aterramento funcionando.\n\n"
        "**O que observar no seu prédio:**\n"
        "- cabos de descida soltos, rompidos ou dobrados;\n"
        "- captores tortos ou caídos na cobertura;\n"
        "- antenas, placas solares ou equipamentos novos no telhado sem ligação ao SPDA;\n"
        "- caixas de inspeção quebradas, sem tampa ou soterradas.\n\n"
        "Se notar algo assim, abra um pedido pelo portal. Depois de um raio no prédio, também é recomendada "
        "uma inspeção."),
    2: ("DPS: o protetor contra surtos que salva os seus equipamentos",
        "O DPS (Dispositivo de Proteção contra Surtos) fica nos quadros elétricos e desvia para a terra as "
        "sobretensões causadas por raios próximos e manobras da rede. Ele protege elevadores, portões, "
        "interfones, câmeras e os aparelhos dos moradores e colaboradores.\n\n"
        "**Bom saber:**\n"
        "- o DPS se desgasta a cada surto e pode chegar ao fim da vida útil sem você perceber — muitos modelos "
        "têm uma janelinha que muda de cor;\n"
        "- ele só funciona com um bom aterramento;\n"
        "- linhas de telefone, internet e câmeras também podem precisar de proteção.\n\n"
        "Na próxima inspeção, pedimos para verificar os DPS dos quadros."),
    3: ("Aterramento: a base de toda a segurança elétrica",
        "O aterramento é o caminho seguro para a corrente em caso de falha ou de descarga atmosférica. Ele serve "
        "ao SPDA, aos quadros elétricos e aos equipamentos. Com o tempo, conexões corroem e o solo muda.\n\n"
        "**Por que medir periodicamente:**\n"
        "- conexões enterradas podem se soltar ou oxidar sem nenhum sinal visível;\n"
        "- reformas e obras no entorno podem danificar eletrodos e cabos;\n"
        "- a medição registrada no laudo permite comparar a evolução ao longo dos anos.\n\n"
        "O histórico das medições do seu prédio fica guardado nos laudos disponíveis no portal."),
    4: ("Reformou ou ampliou? O SPDA precisa acompanhar",
        "Ampliações, coberturas novas, troca de telhado, instalação de placas solares, antenas ou caixas d'água "
        "mudam a área que o para-raios precisa proteger. Um SPDA projetado para o prédio antigo pode deixar "
        "partes novas descobertas.\n\n"
        "**Antes e depois de uma obra:**\n"
        "- avise a Superposição sobre mudanças na cobertura ou na fachada;\n"
        "- não retire nem desvie cabos de descida sem orientação técnica;\n"
        "- peça a revisão do projeto e uma inspeção ao final da obra.\n\n"
        "Pelo portal você pode enviar fotos e documentos da reforma."),
    5: ("Quadros elétricos: sinais de alerta que qualquer um pode ver",
        "Muitos problemas elétricos dão sinais antes de virar um incidente. O zelador ou a manutenção podem "
        "observar, sem abrir nada:\n\n"
        "- cheiro de queimado ou plástico derretido perto do quadro;\n"
        "- disjuntores que desarmam com frequência;\n"
        "- quadro quente ao toque, com barulho (zumbido) ou manchas escuras;\n"
        "- portas sem fecho, tampas faltando ou o quadro usado para guardar objetos.\n\n"
        "Encontrou algo assim? Não mexa nas partes internas: abra um pedido pelo portal ou use o botão "
        "🚨 Urgente em caso de risco."),
    6: ("NR-10: o que é o prontuário das instalações elétricas",
        "Empresas e condomínios com instalações elétricas precisam manter a documentação organizada: diagramas, "
        "laudos, procedimentos de trabalho e registros de inspeção. Esse conjunto é chamado de prontuário das "
        "instalações elétricas (NR-10), quando aplicável.\n\n"
        "**Por que isso importa:**\n"
        "- facilita a manutenção e o atendimento de emergências;\n"
        "- é pedido em fiscalizações, auditorias e pelo seguro;\n"
        "- mostra que a gestão está cuidando da segurança das pessoas.\n\n"
        "Os laudos e ARTs que entregamos ficam todos no portal, prontos para compor o seu prontuário."),
    7: ("Termografia: enxergando o calor antes da falha",
        "A termografia usa uma câmera infravermelha para encontrar pontos quentes em quadros, disjuntores, "
        "barramentos e conexões — com a instalação funcionando, sem desligar nada.\n\n"
        "**O que ela revela:**\n"
        "- conexões frouxas ou oxidadas;\n"
        "- disjuntores e cabos sobrecarregados;\n"
        "- desequilíbrio entre fases.\n\n"
        "É uma das formas mais eficientes de manutenção preditiva: o problema é corrigido no momento planejado, "
        "e não depois de uma parada ou de um princípio de incêndio."),
    8: ("Prepare o prédio antes da temporada de chuvas",
        "A primavera traz de volta as tempestades. Agosto e setembro são bons meses para revisar o SPDA e a "
        "parte elétrica com calma.\n\n"
        "**Checklist rápido:**\n"
        "- laudo do SPDA dentro da validade (veja abaixo a situação do seu prédio);\n"
        "- pendências do último laudo já corrigidas;\n"
        "- DPS dos quadros em bom estado;\n"
        "- cobertura sem equipamentos novos desprotegidos.\n\n"
        "Para agendar uma inspeção, use o botão Solicitar serviço no portal."),
    9: ("Antenas, placas solares e equipamentos na cobertura",
        "A cobertura costuma ganhar equipamentos ao longo dos anos: antenas, câmeras, placas solares, "
        "condensadoras de ar-condicionado. Cada um deles pode ficar exposto às descargas se não estiver dentro "
        "da área protegida pelo SPDA ou interligado a ele.\n\n"
        "**Boas práticas:**\n"
        "- consulte um técnico antes de instalar algo novo no telhado;\n"
        "- equipamentos metálicos geralmente precisam ser interligados ao sistema;\n"
        "- os cabos desses equipamentos também podem precisar de DPS.\n\n"
        "Se instalou algo recentemente, conte para nós pelo portal."),
    10: ("Depois de um raio: o que fazer",
         "Se o prédio foi atingido ou houve um raio muito próximo:\n\n"
         "1. verifique se há cheiro de queimado, fumaça ou equipamentos desligados;\n"
         "2. não toque em cabos de descida, grades ou estruturas metálicas durante a tempestade;\n"
         "3. depois, observe se há cabos rompidos, captores danificados ou marcas de queimado;\n"
         "4. registre fotos e abra um pedido pelo portal.\n\n"
         "Após uma descarga direta, é recomendada uma inspeção do SPDA, mesmo que tudo pareça normal. "
         "Em caso de risco, use o botão 🚨 Urgente no portal."),
    11: ("Validade do laudo: como acompanhar e por que renovar em dia",
         "O laudo de inspeção do SPDA e das instalações elétricas tem uma validade, que vem indicada no próprio "
         "documento. Manter em dia é importante para a segurança, para o seguro do prédio, para o Corpo de "
         "Bombeiros e para a prestação de contas do síndico ou da gestão.\n\n"
         "**No portal você:**\n"
         "- vê a data de vencimento de cada serviço;\n"
         "- recebe avisos antes do vencimento;\n"
         "- pede a renovação com um clique.\n\n"
         "Abaixo está a situação atual do seu prédio."),
    12: ("Planejamento do próximo ano: segurança elétrica no orçamento",
         "Dezembro é época de aprovar o orçamento do ano seguinte. Vale incluir:\n\n"
         "- renovação dos laudos que vencem no próximo ano;\n"
         "- correção das pendências apontadas no último laudo;\n"
         "- medição de aterramento e termografia dos quadros;\n"
         "- adequações por ampliações ou novos equipamentos.\n\n"
         "Precisa de uma proposta para apresentar na assembleia ou na diretoria? Peça pelo portal e enviamos "
         "o orçamento detalhado."),
}


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def mes_chave(d: date | None = None) -> str:
    d = d or date.today()
    return f"{d.year:04d}-{d.month:02d}"


def edicao(mes: str) -> dict:
    """Edição salva do mês ou, se não houver, o tema padrão."""
    preparar()
    with banco.conectar() as con:
        r = con.execute("SELECT titulo, texto, dia_envio, aprovado_em FROM boletim_edicoes WHERE mes = ?",
                        (mes,)).fetchone()
    if r:
        return dict(mes=mes, titulo=r[0] or "", texto=r[1] or "", dia_envio=int(r[2] or 5), aprovado_em=r[3])
    t, x = TEMAS[int(mes[5:7])]
    return dict(mes=mes, titulo=t, texto=x, dia_envio=5, aprovado_em=None)


def salvar(mes: str, titulo: str, texto: str, dia_envio: int, aprovar: bool | None = None) -> None:
    preparar()
    atual = edicao(mes)
    aprovado = atual["aprovado_em"] if aprovar is None else (_agora() if aprovar else None)
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO boletim_edicoes (mes, titulo, texto, dia_envio, aprovado_em, criado_em) "
                    "VALUES (?, ?, ?, ?, ?, COALESCE((SELECT criado_em FROM boletim_edicoes WHERE mes = ?), ?))",
                    (mes, titulo.strip(), texto.strip(), int(dia_envio), aprovado, mes, _agora()))


# -----------------------------------------------------------------------------
# Destinatários
# -----------------------------------------------------------------------------
def optout() -> set[str]:
    preparar()
    with banco.conectar() as con:
        return {r[0] for r in con.execute("SELECT email FROM boletim_optout").fetchall()}


def sair(email: str, origem: str = "sistema") -> None:
    preparar()
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO boletim_optout (email, saiu_em, origem) VALUES (?, ?, ?)",
                    ((email or "").strip().lower(), _agora(), origem))


def voltar(email: str) -> None:
    preparar()
    with banco.conectar() as con:
        con.execute("DELETE FROM boletim_optout WHERE email = ?", ((email or "").strip().lower(),))


def destinatarios() -> list[tuple[str, str]]:
    """(e-mail, cliente) de todos os acessos ativos do portal, menos quem saiu. Um e-mail com vários clientes
    recebe um boletim por cliente (cada um com a situação daquele prédio)."""
    fora = optout()
    with banco.conectar() as con:
        try:
            rows = con.execute("SELECT DISTINCT email, cliente FROM portal_acessos WHERE ativo = 1").fetchall()
        except Exception:  # noqa: BLE001
            rows = []
    return sorted([(e, c) for e, c in rows if e and e not in fora], key=lambda x: (x[1].upper(), x[0]))


# -----------------------------------------------------------------------------
# Conteúdo personalizado
# -----------------------------------------------------------------------------
def situacao(cliente: str, hoje: date | None = None) -> list[str]:
    """Linhas curtas sobre o prédio do cliente: validade dos serviços e pendências abertas."""
    hoje = hoje or date.today()
    linhas = []
    with banco.conectar() as con:
        try:
            rows = con.execute("""
                SELECT COALESCE(NULLIF(TRIM(p.descricao), ''), p.tipo_servico), pp.validade_ate
                FROM projeto_portal pp JOIN projetos p ON p.id = pp.projeto_id
                WHERE p.cliente = ? AND pp.validade_ate IS NOT NULL AND pp.validade_ate != ''
                  AND COALESCE(pp.visivel, 1) = 1 AND p.status != 'Cancelado'
                ORDER BY pp.validade_ate""", (cliente,)).fetchall()
        except Exception:  # noqa: BLE001
            rows = []
        for serv, val in rows[:4]:
            try:
                d = date.fromisoformat(str(val)[:10])
            except ValueError:
                continue
            dias = (d - hoje).days
            if dias < 0:
                s = f"⛔ {serv}: venceu em {d:%d/%m/%Y} — recomendamos renovar"
            elif dias <= 90:
                s = f"⏰ {serv}: vence em {d:%d/%m/%Y} (faltam {dias} dias)"
            else:
                s = f"✅ {serv}: válido até {d:%d/%m/%Y}"
            linhas.append(s)
    try:
        import pendencias
        ncs = pendencias.do_cliente(cliente)
        n = int(ncs["informado_em"].isna().sum()) if not ncs.empty else 0
        if n:
            linhas.append(f"🔧 {n} pendência(s) do último laudo ainda em aberto (veja no portal)")
    except Exception:  # noqa: BLE001
        pass
    return linhas


def _md_para_html(texto: str) -> str:
    """Markdown simples (negrito, listas, parágrafos) → HTML de e-mail."""
    blocos, saida = re.split(r"\n\s*\n", (texto or "").strip()), []
    for b in blocos:
        linhas = [l.strip() for l in b.splitlines() if l.strip()]
        if not linhas:
            continue
        def fmt(s):
            s = escape(s)
            return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        if all(re.match(r"^([-•]|\d+[.)])\s+", l) for l in linhas):
            tag = "ol" if re.match(r"^\d", linhas[0]) else "ul"
            itens = "".join(f"<li style='margin:3px 0'>{fmt(re.sub(r'^([-•]|\d+[.)])\s+', '', l))}</li>" for l in linhas)
            saida.append(f"<{tag} style='margin:6px 0 12px 18px;padding:0'>{itens}</{tag}>")
        else:
            saida.append(f"<p style='margin:0 0 12px'>{'<br>'.join(fmt(l) for l in linhas)}</p>")
    return "".join(saida)


def montar(cliente: str, ed: dict, hoje: date | None = None) -> tuple[str, str, str]:
    """(assunto, texto, html) do boletim para um cliente."""
    hoje = hoje or date.today()
    mes_nome = MESES[int(ed["mes"][5:7]) - 1]
    ano = ed["mes"][:4]
    url = banco._segredo("PORTAL_URL") or ""
    whats = ""
    try:
        with banco.conectar() as con:
            r = con.execute("SELECT valor FROM config WHERE chave = 'portal_whatsapp'").fetchone()
            whats = re.sub(r"\D", "", r[0]) if r and r[0] else ""
    except Exception:  # noqa: BLE001
        pass
    sit = situacao(cliente, hoje)
    assunto = f"Boletim Técnico de {mes_nome} — {ed['titulo']}"

    texto = (f"Boletim Técnico — {mes_nome}/{ano}\n{cliente}\n\n{ed['titulo']}\n\n"
             + re.sub(r"\*\*(.+?)\*\*", r"\1", ed["texto"]) + "\n\n")
    if sit:
        texto += "Situação do seu prédio\n" + "\n".join(f"- {s}" for s in sit) + "\n\n"
    if url:
        texto += f"Portal do Cliente: {url}\n\n"
    texto += ("Superposição Engenharia — SPDA, aterramento e laudos técnicos.\n"
              "Para não receber mais este boletim, responda este e-mail com a palavra SAIR.")

    bloco_sit = ""
    if sit:
        itens = "".join(f"<li style='margin:4px 0'>{escape(s)}</li>" for s in sit)
        bloco_sit = (f"<div style='background:#f4f6fa;border-left:4px solid #14233F;border-radius:6px;padding:12px 16px;"
                     f"margin:18px 0'><b style='color:#14233F'>Situação do seu prédio</b>"
                     f"<ul style='margin:8px 0 0 18px;padding:0'>{itens}</ul></div>")
    botao = (f"<p style='text-align:center;margin:22px 0'><a href='{escape(url)}' style='background:#C62A36;"
             f"color:#fff;text-decoration:none;padding:12px 22px;border-radius:8px;font-weight:bold'>"
             f"Abrir o Portal do Cliente</a></p>") if url else ""
    wpp = (f"<p style='text-align:center;margin:0 0 10px'><a href='https://wa.me/55{whats}' "
           f"style='color:#14233F'>Falar no WhatsApp</a></p>") if whats else ""
    html = f"""<div style="background:#eef1f6;padding:18px 0;font-family:Arial,Helvetica,sans-serif;color:#1d2433">
<div style="max-width:600px;margin:0 auto;background:#fff;border-radius:12px;overflow:hidden">
 <div style="background:#14233F;padding:20px 24px;color:#fff">
  <div style="font-size:20px;font-weight:bold;letter-spacing:.5px">Superposição Engenharia</div>
  <div style="display:inline-block;margin-top:6px;background:#C62A36;border-radius:99px;padding:2px 12px;
   font-size:13px;font-weight:bold">Boletim Técnico · {escape(mes_nome)}/{escape(ano)}</div>
  <div style="font-size:12px;color:#C9D2E3;margin-top:6px">{escape(cliente)}</div>
 </div>
 <div style="padding:22px 24px;font-size:15px;line-height:1.55">
  <h2 style="color:#14233F;font-size:20px;margin:0 0 14px">{escape(ed['titulo'])}</h2>
  {_md_para_html(ed['texto'])}
  {bloco_sit}
  {botao}{wpp}
 </div>
 <div style="background:#f4f6fa;padding:14px 24px;font-size:12px;color:#5a6478">
  Superposição Engenharia — SPDA, aterramento, energia e laudos técnicos.<br>
  Você recebe este boletim por ter acesso ao Portal do Cliente. Para não receber mais, responda com a palavra
  <b>SAIR</b>{' ou desmarque em 🔔 Avisos no celular, no portal' if url else ''}.
 </div>
</div></div>"""
    return assunto, texto, html


# -----------------------------------------------------------------------------
# Envio
# -----------------------------------------------------------------------------
def ja_enviados(mes: str) -> set[tuple[str, str]]:
    preparar()
    with banco.conectar() as con:
        return {(r[0], r[1]) for r in con.execute(
            "SELECT email, cliente FROM boletim_envios WHERE mes = ? AND erro IS NULL", (mes,)).fetchall()}


def enviar_teste(mes: str, para: str, cliente: str | None = None) -> None:
    import email_envio
    ed = edicao(mes)
    cli = cliente or (destinatarios()[0][1] if destinatarios() else "Cliente exemplo")
    assunto, texto, html = montar(cli, ed)
    email_envio.enviar(para, "[TESTE] " + assunto, texto, html)


def enviar_mes(mes: str, limite: int = 400) -> dict:
    """Envia a edição do mês para quem ainda não recebeu. Devolve {'enviados', 'falhas', 'pendentes'}."""
    import email_envio
    ed = edicao(mes)
    feitos = ja_enviados(mes)
    fila = [(e, c) for e, c in destinatarios() if (e, c) not in feitos]
    enviados, falhas = 0, []
    for e, c in fila[:limite]:
        assunto, texto, html = montar(c, ed)
        erro = None
        try:
            email_envio.enviar(e, assunto, texto, html)
            enviados += 1
        except Exception as x:  # noqa: BLE001
            erro = str(x)[:300]
            falhas.append((e, c, erro))
        with banco.conectar() as con:
            con.execute("INSERT OR REPLACE INTO boletim_envios (mes, email, cliente, enviado_em, erro) "
                        "VALUES (?, ?, ?, ?, ?)", (mes, e, c, _agora(), erro))
    return dict(enviados=enviados, falhas=falhas, pendentes=max(0, len(fila) - limite))


def envio_automatico(hoje: date | None = None) -> dict | None:
    """Chamado pelo robô diário: envia a edição do mês se estiver aprovada e já for o dia de envio."""
    hoje = hoje or date.today()
    mes = mes_chave(hoje)
    ed = edicao(mes)
    if not ed["aprovado_em"] or hoje.day < int(ed["dia_envio"] or 5):
        return None
    res = enviar_mes(mes)
    return res if res["enviados"] or res["falhas"] else None


def resumo_envios(mes: str) -> tuple[int, int]:
    preparar()
    with banco.conectar() as con:
        ok = con.execute("SELECT COUNT(*) FROM boletim_envios WHERE mes = ? AND erro IS NULL", (mes,)).fetchone()[0]
        er = con.execute("SELECT COUNT(*) FROM boletim_envios WHERE mes = ? AND erro IS NOT NULL", (mes,)).fetchone()[0]
    return ok, er


# -----------------------------------------------------------------------------
# Tela do sistema (🌐 Portal do cliente → 📰 Boletim técnico)
# -----------------------------------------------------------------------------
def secao_admin() -> None:
    import streamlit as st
    import email_envio

    preparar()
    hoje = date.today()
    proximo = date(hoje.year + (hoje.month == 12), 1 if hoje.month == 12 else hoje.month + 1, 1)
    meses = [mes_chave(hoje), mes_chave(proximo)]
    st.caption("Um e-mail por mês para todos os clientes com e-mail liberado no portal: um tema técnico + a "
               "situação do prédio de cada um (validades e pendências) + o botão do portal. Cada mês já vem com um "
               "tema pronto — revise, mande um teste para você e aprove.")
    mes = st.segmented_control("Edição", meses, default=meses[0], key="bt_mes",
                               format_func=lambda m: f"{MESES[int(m[5:7]) - 1].capitalize()}/{m[:4]}") or meses[0]
    ed = edicao(mes)
    dest = destinatarios()
    ok, er = resumo_envios(mes)
    a, b, c = st.columns(3)
    a.metric("Destinatários", len(dest), help="E-mails liberados no portal (todos os clientes), menos quem saiu.")
    b.metric("Já enviados nesta edição", ok)
    c.metric("Situação", "✅ Aprovado" if ed["aprovado_em"] else "📝 Rascunho")

    with st.form(f"bt_form_{mes}"):
        titulo = st.text_input("Título", value=ed["titulo"])
        texto = st.text_area("Texto (use **negrito** e listas com - no começo da linha)", value=ed["texto"],
                             height=300)
        dia = st.number_input("Enviar a partir do dia", min_value=1, max_value=28, value=int(ed["dia_envio"] or 5),
                              help="O robô diário envia a edição aprovada a partir deste dia do mês.")
        x, y = st.columns(2)
        salvar_bt = x.form_submit_button("💾 Salvar rascunho", width="stretch")
        aprovar_bt = y.form_submit_button("✅ Aprovar e agendar", type="primary", width="stretch")
    if salvar_bt or aprovar_bt:
        salvar(mes, titulo, texto, int(dia), aprovar=True if aprovar_bt else None)
        st.toast("Boletim aprovado — o robô envia a partir do dia " + str(int(dia)) if aprovar_bt else
                 "Rascunho salvo.", icon="📰")
        st.rerun()
    if ed["aprovado_em"] and st.button("Voltar para rascunho (cancelar o agendamento)", key=f"bt_desap_{mes}"):
        salvar(mes, ed["titulo"], ed["texto"], ed["dia_envio"], aprovar=False)
        st.rerun()

    with st.expander("👁️ Prévia do e-mail"):
        cli_prev = st.selectbox("Ver como o cliente", [c for _e, c in dest] or ["Cliente exemplo"], key=f"bt_prev_{mes}")
        _a, _t, html = montar(cli_prev, edicao(mes))
        st.caption(f"Assunto: **{_a}**")
        st.html(html)

    st.markdown("**Envio**")
    k1, k2 = st.columns(2)
    para_teste = email_envio.para_empresa() or ""
    if k1.button(f"✉️ Mandar teste para {para_teste or 'a empresa'}", width="stretch", key=f"bt_teste_{mes}",
                 disabled=not (para_teste and email_envio.configurado())):
        try:
            enviar_teste(mes, para_teste)
            st.success("Teste enviado. Confira a caixa de entrada (e o spam).")
        except Exception as e:  # noqa: BLE001
            st.error(f"Não consegui enviar: {e}")
    faltam = len([1 for e, c in dest if (e, c) not in ja_enviados(mes)])
    if k2.button(f"🚀 Enviar agora para {faltam} destinatário(s)", type="primary", width="stretch",
                 key=f"bt_enviar_{mes}", disabled=not (faltam and email_envio.configurado())):
        salvar(mes, ed["titulo"], ed["texto"], ed["dia_envio"], aprovar=True)
        with st.spinner("Enviando…"):
            r = enviar_mes(mes)
        st.success(f"{r['enviados']} enviado(s)." + (f" {len(r['falhas'])} falha(s)." if r["falhas"] else ""))
    st.caption("Cada e-mail recebe a edição uma vez só. Novos e-mails liberados no meio do mês recebem no próximo "
               "envio do robô (ou pelo botão).")

    with st.expander(f"🚫 Não recebem ({len(optout())})"):
        st.caption("Quem respondeu SAIR ou desmarcou no portal. Para tirar alguém da lista, digite o e-mail.")
        for e in sorted(optout()):
            c1, c2 = st.columns([4, 1])
            c1.write(e)
            if c2.button("Voltar a receber", key=f"bt_volta_{e}"):
                voltar(e)
                st.rerun()
        novo = st.text_input("E-mail que pediu para sair", key="bt_sair_novo")
        if st.button("Marcar como 'não recebe'", key="bt_sair_ok") and "@" in novo:
            sair(novo, "resposta SAIR")
            st.rerun()
