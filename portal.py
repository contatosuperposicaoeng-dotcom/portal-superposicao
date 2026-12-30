"""
portal.py — Portal do Cliente da Superposição Engenharia.

O cliente entra com o e-mail cadastrado e um código enviado por e-mail, e vê só o que é dele:
serviços e etapas, documentos (laudos, ARTs, relatórios), vencimentos dos laudos e as
solicitações de orçamento / visita / manutenção.

Rodar:  streamlit run portal.py
Secrets: TURSO_DATABASE_URL, TURSO_AUTH_TOKEN, PORTAL_SEGREDO, SMTP_USUARIO, SMTP_SENHA (ver email_envio.py)
"""
from __future__ import annotations

import io
import zipfile
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

import aparelhos
import banco
import comunicados
import email_envio
import drive_docs
import lgpd
import linha_tempo
import marca
import notificacoes
import pendencias
import recebidos
import tempo
import urgente
import portal_dados as pdados

def _icone_aba():
    """Ícone da aba do navegador: emblema dos 10 anos (cai para ⚡ se algo falhar)."""
    try:
        import base64 as _b64, io as _io
        from PIL import Image as _Img
        import marca as _marca
        return _Img.open(_io.BytesIO(_b64.b64decode(_marca.EMBLEMA_10ANOS.split(",", 1)[1])))
    except Exception:  # noqa: BLE001
        return "⚡"


st.set_page_config(page_title="Portal do Cliente — Superposição Engenharia", page_icon=_icone_aba(), layout="wide")

st.markdown("""
<style>
  [data-testid="stSidebar"] {display:none;}
  .sp-aval {background:#FFF7E6; border:1px solid #F5D89A; border-radius:10px; padding:10px 14px; margin:0 0 12px;
    font-size:.92rem; color:#14233F}
  .sp-aval a {color:#C62A36; font-weight:700; margin-left:4px}
  .sp-linha {border-left:3px solid #E6E9EF; margin:10px 0 2px 6px; padding-left:14px}
  .sp-ev {position:relative; margin:0 0 10px; font-size:.92rem; color:#14233F}
  .sp-ev::before {content:""; position:absolute; left:-21px; top:5px; width:11px; height:11px;
    border-radius:50%; background:#C62A36; border:2px solid #fff; box-shadow:0 0 0 1px #C62A36}
  .sp-ev-data {display:inline-block; min-width:86px; color:#4A5468; font-size:.82rem}
  .sp-ev small {color:#4A5468; margin-left:86px}
  .sp-topo {display:flex;align-items:center;gap:14px;margin:0 0 12px;padding:12px 16px;border-radius:14px;
    background:radial-gradient(circle at 12% 20%, rgba(198,42,54,.30), transparent 45%),
               linear-gradient(135deg,#14233F 0%,#1C3157 100%);
    box-shadow:0 2px 10px rgba(0,0,0,.18)}
  .sp-topo img {height:72px;flex-shrink:0}
  .sp-topo h1 {font-size:2.15rem !important;font-weight:800 !important;letter-spacing:.03em;line-height:1.15;
    margin:0 !important;padding:0 !important;color:#FFFFFF !important}
  .sp-topo .sp-sub {display:inline-block;margin-top:6px;padding:2px 12px;border-radius:999px;
    background:#C62A36;color:#FFFFFF;font-size:.92rem;font-weight:700;letter-spacing:.02em}
  .sp-topo .sp-areas {display:block;margin-top:5px;font-size:.8rem;color:#C2CBDD}
  @media (max-width: 640px) {
    .sp-topo {padding:10px 12px;gap:10px}
    .sp-topo img {height:58px}
    .sp-topo h1 {font-size:1.7rem !important}
    .sp-topo .sp-sub {font-size:.82rem}
    .sp-topo .sp-areas {font-size:.72rem}
  }
  button[kind^="primary"] {background:#C62A36 !important;border-color:#C62A36 !important;color:#fff !important}
  button[kind^="primary"]:hover {background:#A8222D !important;border-color:#A8222D !important}
  .sp-chip {display:inline-block;padding:2px 10px;border-radius:999px;font-size:.85rem;font-weight:600}
  .sp-ok {background:#e6f4ea;color:#137333} .sp-alerta {background:#fef7e0;color:#8a5a00}
  .sp-vencido {background:#fce8e6;color:#a50e0e} .sp-neutro {background:#eef1f4;color:#3c4043}
</style>""", unsafe_allow_html=True)


def topo(subtitulo: str = "Portal do Cliente") -> None:
    st.markdown(f'''<div class="sp-topo"><img src="{marca.EMBLEMA_10ANOS_CLARO}" alt="10 anos">
      <div><h1>Superposição Engenharia</h1>
      <span class="sp-sub">{subtitulo}</span>
      <span class="sp-areas">SPDA · Aterramento · Energia · Laudos técnicos</span></div></div>''',
                unsafe_allow_html=True)


def br(data_iso) -> str:
    try:
        return pd.to_datetime(str(data_iso)[:10]).strftime("%d/%m/%Y")
    except Exception:
        return "—"


def tamanho(n) -> str:
    n = float(n or 0)
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.0f} KB"


# =============================================================================
# ENTRADA (e-mail + código)
# =============================================================================
ESTILO_ENTRADA = """
<style>
  header[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"] {display:none !important;}
  [data-testid="stAppViewContainer"] {background:#ffffff;}
  /* painel azul fixo à esquerda */
  .sp-painel {position:fixed; top:0; left:0; bottom:0; width:50vw; z-index:0;
    background:
      radial-gradient(circle at 18% 22%, rgba(198,42,54,.28), transparent 42%),
      radial-gradient(circle at 85% 90%, rgba(255,255,255,.07), transparent 40%),
      linear-gradient(160deg, #1B2E52 0%, #14233F 55%, #0E1A30 100%);
    color:#fff; display:flex; flex-direction:column; justify-content:center;
    padding:4vh 7vw 4vh 6vw; overflow:hidden;}
  .sp-painel::after {content:""; position:absolute; top:-10%; right:-9vw; width:18vw; height:120%;
    background:#ffffff; border-radius:50% 0 0 50% / 50% 0 0 50%;}
  .sp-painel .sp-raios {position:absolute; inset:0; opacity:.09; pointer-events:none;}
  .sp-painel .sp-marca {max-width:26rem; text-align:center; margin-bottom:5vh; position:relative;}
  .sp-painel .sp-logo {width:min(230px, 19vw); display:inline-block;}
  .sp-painel h2 {font-size:clamp(1.5rem, 2.4vw, 2.3rem); line-height:1.18; font-weight:700;
    margin:0 0 14px; color:#fff; position:relative; max-width:26rem;}
  .sp-painel h2 em {font-style:normal; color:#E8616B;}
  .sp-painel p.sp-sub {font-size:1rem; color:#C9D2E3; margin:0 0 26px; max-width:26rem; position:relative;}
  .sp-painel ul {list-style:none; padding:0; margin:0; position:relative;}
  .sp-painel li {display:flex; align-items:center; gap:12px; margin:0 0 12px; font-size:.98rem; color:#E7ECF5;}
  .sp-painel li i {flex:none; width:34px; height:34px; border-radius:10px; background:rgba(255,255,255,.1);
    display:flex; align-items:center; justify-content:center; font-style:normal; font-size:1rem;}
  .sp-painel .sp-rodape {position:relative; margin-top:3vh; font-size:.78rem; color:#8E9BB4;}
  /* formulário à direita */
  .block-container {padding-top:0 !important;}
  section.main > div, [data-testid="stMain"] {padding-left:50vw;}
  [data-testid="stMainBlockContainer"], .block-container {max-width:440px !important; margin:0 auto;}
  .sp-cabeca {margin-top:16vh; margin-bottom:8px; text-align:center;}
  .sp-cabeca img {height:58px; margin-bottom:22px;}
  .sp-cabeca h1 {font-size:2.1rem; font-weight:800; color:#14233F; margin:0; padding:0;}
  .sp-cabeca h1 a, .sp-cabeca [data-testid="stHeaderActionElements"] {display:none !important;}
  .sp-cabeca p {color:#4A5468; margin:6px 0 0; font-size:.97rem;}
  [data-testid="stForm"] {border:none !important; padding:0 !important;}
  [data-testid="stTextInput"] input {border-radius:10px; padding:12px 14px; font-size:1rem;}
  [data-testid="stFormSubmitButton"] button, .stButton button {border-radius:10px; padding:10px 0; font-weight:700;}
  [data-testid="stFormSubmitButton"] button[kind^="primary"] {
    background:linear-gradient(90deg, #C62A36, #E8616B) !important; border:none !important;
    box-shadow:0 8px 18px rgba(198,42,54,.25);}
  .sp-ajuda {color:#4A5468; font-size:.86rem; margin-top:18px; line-height:1.5; text-align:center;}
  .sp-ajuda b {color:#14233F;}
  @media (max-height: 720px) and (min-width: 901px) {
    .sp-painel .sp-logo {width:min(150px, 13vw);} .sp-painel .sp-marca {margin-bottom:3vh;}
    .sp-painel h2 {font-size:clamp(1.3rem, 2vw, 1.8rem);} .sp-painel p.sp-sub {margin-bottom:16px;}
    .sp-painel li {margin-bottom:8px;} .sp-painel li i {width:30px; height:30px;}
  }
  /* celular: painel vira faixa no topo */
  @media (max-width: 900px) {
    .sp-painel {position:relative; width:auto; padding:34px 24px 40px; margin:-1rem -1rem 0;}
    .sp-painel::after, .sp-painel ul, .sp-painel .sp-rodape {display:none;}
    .sp-painel .sp-logo {width:118px;} .sp-painel .sp-marca {margin-bottom:18px;}
    section.main > div, [data-testid="stMain"] {padding-left:0;}
    .sp-cabeca {margin-top:28px;} .sp-cabeca img {display:none;}
  }
</style>
"""

RAIOS_SVG = """<svg class="sp-raios" viewBox="0 0 600 800" preserveAspectRatio="xMidYMid slice" xmlns="http://www.w3.org/2000/svg">
<g fill="none" stroke="#fff" stroke-width="2">
<path d="M80 0 L130 180 L95 190 L160 400 L120 410 L190 640"/>
<path d="M420 40 L380 230 L415 238 L350 470 L390 480 L330 800"/>
<path d="M0 520 C150 470 260 560 600 500"/><path d="M0 600 C180 560 300 640 600 590"/>
<path d="M0 680 C200 650 320 720 600 680"/></g></svg>"""


def painel_marca() -> None:
    st.markdown(f"""{ESTILO_ENTRADA}
<div class="sp-painel">{RAIOS_SVG}
  <div class="sp-marca"><img class="sp-logo" src="{marca.SELO_10ANOS_CLARO}" alt="Superposição Engenharia — 10 anos"></div>
  <h2>Seus laudos, documentos e prazos <em>em um só lugar.</em></h2>
  <p class="sp-sub">Portal do Cliente da Superposição Engenharia: acompanhe os serviços de SPDA,
  aterramento e energia da sua empresa.</p>
  <ul>
    <li><i>📋</i>Etapa de cada serviço em andamento</li>
    <li><i>📄</i>Laudos, ARTs e relatórios para baixar</li>
    <li><i>⏰</i>Aviso de vencimento e renovação dos laudos</li>
    <li><i>💬</i>Pedidos de orçamento e visitas técnicas</li>
  </ul>
  <div class="sp-rodape">NBR 5419 · NBR 5410 · NR-10</div>
</div>""", unsafe_allow_html=True)


def cabeca(titulo: str, texto: str) -> None:
    st.markdown(f"""<div class="sp-cabeca"><img src="{marca.SIMBOLO_VERMELHO}" alt="">
<h1>{titulo}</h1><p>{texto}</p></div>""", unsafe_allow_html=True)


# -----------------------------------------------------------------------------
# Lembrar este aparelho (30 dias) — identificador guardado no navegador
# -----------------------------------------------------------------------------
_LEMBRAR_JS = """
export default function(component) {
  const { data, setTriggerValue } = component;
  const K = "sp_portal_lembrar";
  try {
    if (data.acao === "salvar" && data.token) { localStorage.setItem(K, data.token); }
    else if (data.acao === "apagar") { localStorage.removeItem(K); window.__spLembrarLido = false; }
    else if (data.acao === "ler" && !window.__spLembrarLido) {
      window.__spLembrarLido = true;
      const t = localStorage.getItem(K);
      if (t) setTriggerValue("token", t);
    }
  } catch (e) {}
}
"""
_lembrar_comp = None


def _lembrar(acao: str, token: str | None = None):
    global _lembrar_comp
    try:
        if _lembrar_comp is None:
            _lembrar_comp = st.components.v2.component("sp_lembrar_aparelho", js=_LEMBRAR_JS)
        dados = {"acao": acao} | ({"token": token} if token else {})
        return _lembrar_comp(data=dados, key=f"pc_lembrar_{acao}", on_token_change=lambda: None)
    except Exception:  # noqa: BLE001
        return None


def _navegador() -> str:
    try:
        return st.context.headers.get("User-Agent", "")
    except Exception:  # noqa: BLE001
        return ""


def sair() -> None:
    """Sai do portal e esquece este aparelho."""
    aparelhos.revogar(st.session_state.get("pc_token"))
    st.session_state.clear()
    st.session_state["pc_lembrar_apagar"] = True


def entrada_automatica() -> bool:
    """Se o navegador tem um identificador válido, entra direto. Devolve True se entrou."""
    if st.session_state.get("pc_lembrar_apagar"):
        _lembrar("apagar")
        return False
    r = _lembrar("ler")
    token = getattr(r, "token", None) if r is not None else None
    if not token or st.session_state.get("pc_lembrar_tentou") == token:
        return False
    st.session_state["pc_lembrar_tentou"] = token
    email = aparelhos.validar(token)
    clientes = pdados.clientes_do_email(email) if email else []
    if not clientes:
        aparelhos.revogar(token)
        st.session_state["pc_lembrar_apagar"] = True
        st.rerun()
    st.session_state.update(pc_logado=True, pc_email=email, pc_clientes=clientes, pc_cliente=clientes[0],
                            pc_token=token)
    st.rerun()
    return True


def tela_entrada() -> None:
    painel_marca()
    entrada_automatica()
    if not email_envio.configurado():
        cabeca("Entrar", "")
        st.warning("O portal está em configuração. Tente novamente mais tarde.")
        return
    etapa = st.session_state.get("pc_etapa", "email")
    if etapa == "email":
        cabeca("Entrar", "Acesse os serviços da sua empresa.")
        with st.form("form_entrada_email", border=False):
            email = st.text_input("E-mail", placeholder="nome@empresa.com.br", label_visibility="collapsed")
            enviar = st.form_submit_button("Receber código de acesso", type="primary", width="stretch")
        if enviar:
            email = pdados.normalizar_email(email)
            if "@" not in email or "." not in email.split("@")[-1]:
                st.error("Digite um e-mail válido.")
            else:
                codigo = pdados.gerar_codigo(email)
                if codigo:
                    try:
                        email_envio.enviar_codigo(email, codigo)
                    except Exception:
                        st.error("Não conseguimos enviar o e-mail agora. Tente de novo em alguns minutos.")
                        st.stop()
                st.session_state.update(pc_etapa="codigo", pc_email=email)
                st.rerun()
        st.markdown('<div class="sp-ajuda">Sem senha: enviamos um <b>código de 6 números</b> para o seu e-mail '
                    'a cada acesso.</div>', unsafe_allow_html=True)
        if st.button("🙋 Ainda não tenho acesso — pedir", width="stretch", key="pc_ir_pedido"):
            st.session_state["pc_etapa"] = "pedido"
            st.rerun()
    elif etapa == "pedido":
        tela_pedido_acesso()
    else:
        email = st.session_state.get("pc_email", "")
        cabeca("Digite o código", f"Se <b>{escape(email)}</b> estiver cadastrado, enviamos um código de 6 números. "
                                  "Confira também a caixa de spam.")
        with st.form("form_entrada_codigo", border=False):
            codigo = st.text_input("Código de acesso", max_chars=6, placeholder="000000",
                                   label_visibility="collapsed")
            lembrar = st.checkbox("Lembrar este aparelho por 30 dias", value=True,
                                  help="Não marque em computador compartilhado. \"Sair\" faz o aparelho ser esquecido.")
            entrar = st.form_submit_button("Entrar", type="primary", width="stretch")
        if entrar:
            if pdados.conferir_codigo(email, codigo):
                clientes = pdados.clientes_do_email(email)
                st.session_state.update(pc_logado=True, pc_clientes=clientes,
                                        pc_cliente=clientes[0] if clientes else None)
                st.session_state.pop("pc_lembrar_apagar", None)
                if lembrar and clientes:
                    st.session_state["pc_token"] = aparelhos.criar(email, _navegador())
                    st.session_state["pc_lembrar_salvar"] = True
                st.rerun()
            st.error("Código inválido ou vencido. Confira os números ou peça um novo código.")
        c1, c2 = st.columns(2)
        if c1.button("Pedir novo código", width="stretch"):
            codigo = pdados.gerar_codigo(email)
            if codigo:
                try:
                    email_envio.enviar_codigo(email, codigo)
                except Exception:
                    pass
            st.toast("Se o e-mail estiver cadastrado, um novo código foi enviado.")
        if c2.button("Usar outro e-mail", width="stretch"):
            st.session_state.update(pc_etapa="email", pc_email="")
            st.rerun()



def tela_pedido_acesso() -> None:
    """Formulário "Ainda não tenho acesso": vira um pedido que a Superposição aprova no sistema."""
    import pedidos_acesso
    if st.session_state.get("pc_pedido_ok"):
        cabeca("Pedido enviado", escape(st.session_state["pc_pedido_ok"]))
        if st.button("Voltar para a entrada", width="stretch", key="pc_ped_voltar_ok"):
            st.session_state.pop("pc_pedido_ok", None)
            st.session_state["pc_etapa"] = "email"
            st.rerun()
        return
    cabeca("Pedir acesso", "Preencha os dados abaixo. A Superposição Engenharia confere e libera o seu acesso — "
                           "você recebe um e-mail quando estiver pronto.")
    with st.form("form_pedido_acesso", border=False):
        nome = st.text_input("Seu nome *")
        email = st.text_input("Seu e-mail *", placeholder="nome@empresa.com.br",
                              help="É com ele que você vai entrar no portal.")
        telefone = st.text_input("Telefone / WhatsApp")
        empresa = st.text_input("Empresa ou condomínio *")
        c1, c2 = st.columns(2)
        cnpj_txt = c1.text_input("CNPJ (se souber)", placeholder="00.000.000/0000-00")
        cargo = c2.selectbox("Você é", pedidos_acesso.CARGOS, index=None, placeholder="Escolha")
        mensagem = st.text_area("Mensagem (opcional)", height=70,
                                placeholder="Ex.: sou o novo síndico, assumi em janeiro.")
        concordo = st.checkbox("Concordo que a Superposição Engenharia use estes dados para analisar o meu pedido "
                               "e entrar em contato comigo.")
        enviar = st.form_submit_button("Enviar pedido", type="primary", width="stretch")
    if enviar:
        if st.session_state.get("pc_pedidos_feitos", 0) >= 2:
            st.session_state["pc_pedido_ok"] = "Recebemos o seu pedido. Vamos analisar e responder por e-mail."
            st.rerun()
        if not concordo:
            st.error("Marque a concordância para enviar o pedido.")
        else:
            ok, msg = pedidos_acesso.criar(nome, email, telefone, empresa, cnpj_txt, cargo or "", mensagem)
            if ok:
                st.session_state["pc_pedidos_feitos"] = st.session_state.get("pc_pedidos_feitos", 0) + 1
                st.session_state["pc_pedido_ok"] = msg
                st.rerun()
            st.error(msg)
    if st.button("← Voltar para a entrada", key="pc_ped_voltar", width="stretch"):
        st.session_state["pc_etapa"] = "email"
        st.rerun()


# -----------------------------------------------------------------------------
# Navegação compacta (cabe na tela do celular sem rolar)
# -----------------------------------------------------------------------------
SECOES = [
    ("servicos", "📋", "Meus serviços"),
    ("documentos", "📄", "Documentos"),
    ("vencimentos", "📅", "Vencimentos"),
    ("pendencias", "🔧", "Pendências"),
    ("solicitar", "✉️", "Solicitar serviço"),
    ("enviar", "📤", "Enviar documentos"),
    ("solicitacoes", "🗂️", "Minhas solicitações"),
    ("assistente", "💬", "Assistente"),
    ("ajuda", "❓", "Ajuda"),
    ("avisos", "🔔", "Avisos no celular"),
]

_CSS_COMPACTO = """
<style>
.pc-num{display:grid;grid-template-columns:repeat(4,1fr);gap:.4rem;margin:.1rem 0 .3rem}
.pc-num div{border:1px solid rgba(128,128,128,.35);border-radius:.6rem;padding:.3rem .2rem;text-align:center}
.pc-num b{display:block;font-size:1.2rem;line-height:1.25}
.pc-num span{display:block;font-size:.68rem;line-height:1.15;opacity:.75}
.pc-num .alerta b{color:#d63a3a}
.st-key-pc_menu{gap:.35rem !important}
.st-key-pc_menu button{justify-content:flex-start !important;min-height:2.5rem !important;
  padding:.3rem .9rem !important;text-align:left !important}
.st-key-pc_menu button p{font-size:1rem !important}
</style>
"""


def numeros_compactos(itens) -> None:
    """Quatro números pequenos lado a lado (no lugar dos st.metric grandes)."""
    import html as _html
    caixas = "".join(
        f'<div class="{"alerta" if destaque else ""}"><b>{int(n)}</b><span>{_html.escape(r)}</span></div>'
        for n, r, destaque in itens)
    st.markdown(_CSS_COMPACTO + f'<div class="pc-num">{caixas}</div>', unsafe_allow_html=True)


def menu_secoes(contagem: dict) -> None:
    """Botões um abaixo do outro, todos visíveis sem rolar a página."""
    with st.container(key="pc_menu"):
        for chave, icone, rotulo in SECOES:
            n = contagem.get(chave, 0)
            texto = f"{icone}  {rotulo}" + (f"  ({n})" if n else "")
            if st.button(texto, key=f"pc_sec_{chave}", width="stretch"):
                st.session_state["pc_secao"] = chave
                st.rerun()

# =============================================================================
# ÁREA DO CLIENTE
# =============================================================================
def area_cliente() -> None:
    clientes = st.session_state.get("pc_clientes") or []
    cliente = st.session_state.get("pc_cliente")
    if not cliente or cliente not in pdados.clientes_do_email(st.session_state.get("pc_email", "")):
        sair()   # acesso removido enquanto estava logado
        st.rerun()

    if st.session_state.get("pc_lembrar_salvar") and st.session_state.get("pc_token"):
        _lembrar("salvar", st.session_state["pc_token"])
    if not lgpd.aceitou(st.session_state.get("pc_email", "")):
        tela_privacidade()
        return

    c1, c2 = st.columns([4, 1])
    with c1:
        topo()
    with c2:
        st.write("")
        if st.button("Sair", width="stretch"):
            sair()
            st.rerun()
    if len(clientes) > 1:
        cliente = st.selectbox("Você está vendo", clientes, index=clientes.index(cliente))
        st.session_state["pc_cliente"] = cliente
    t1, t2, t3 = st.columns([3, 1, 1])
    t1.markdown(f"### {cliente}")
    with t2:
        botao_whatsapp(cliente)
    if t3.button("🚨 Urgente", type="primary", width="stretch", key="pc_urg_topo",
                 help="Raio no prédio, descida rompida, queda de energia..."):
        chamado_urgente(cliente)
    if tour_primeiro_acesso():
        return
    faixa_temporal(cliente)
    mural_novos(cliente)

    projetos = pdados.projetos_do_cliente(cliente)
    try:
        drive_docs.sincronizar_cliente(cliente)   # traz arquivos novos da pasta do Drive
    except Exception:  # noqa: BLE001
        pass
    docs = pdados.documentos_do_cliente(cliente)
    unidades = sorted({u.strip() for u in projetos.get("unidade", pd.Series(dtype=str)).dropna() if str(u).strip()})
    if len(unidades) > 1:
        escolha = st.segmented_control("Unidade", ["Todas"] + unidades, default="Todas", key="pc_unidade")
        if escolha and escolha != "Todas":
            projetos = projetos[projetos["unidade"].fillna("").str.strip() == escolha]
            docs = docs[docs["unidade"].fillna("").str.strip().isin([escolha, ""]) | (docs["origem"] == "drive")]
    try:
        pend = pendencias.do_cliente(cliente, projetos["id"].astype(int).tolist())
    except Exception:  # noqa: BLE001
        pend = pd.DataFrame()
    n_pend = int(pend["informado_em"].isna().sum()) if not pend.empty else 0
    andamento = projetos[projetos["etapa"] != "Concluído"]
    com_validade = projetos[projetos["validade_ate"].fillna("") != ""]
    alertas = sum(1 for v in com_validade["validade_ate"]
                  if pdados.situacao_validade(v)[0] in ("vencido", "vence_em_breve"))

    numeros_compactos([
        (len(andamento), "Em andamento", False),
        (len(projetos) - len(andamento), "Concluídos", False),
        (len(docs), "Documentos", False),
        (alertas, "A renovar", alertas > 0),
    ])

    contagem = {"documentos": len(docs), "vencimentos": alertas, "pendencias": n_pend}
    secao = st.session_state.get("pc_secao")
    if secao not in dict((k, r) for k, _, r in SECOES):
        menu_secoes(contagem)
    else:
        icone, rotulo = next((i, r) for k, i, r in SECOES if k == secao)
        v1, v2 = st.columns([1, 3], vertical_alignment="center")
        if v1.button("← Menu", key="pc_voltar_menu", width="stretch"):
            st.session_state["pc_secao"] = None
            st.rerun()
        v2.markdown(f"#### {icone} {rotulo}")
        {
            "servicos": lambda: aba_servicos(projetos, cliente),
            "documentos": lambda: aba_documentos(docs, cliente),
            "vencimentos": lambda: aba_vencimentos(com_validade, cliente),
            "pendencias": lambda: aba_pendencias(pend, cliente),
            "solicitar": lambda: aba_solicitar(cliente, projetos),
            "enviar": lambda: aba_enviar(cliente),
            "solicitacoes": lambda: aba_solicitacoes(cliente),
            "assistente": lambda: aba_assistente(cliente, projetos, docs),
            "ajuda": lambda: aba_ajuda(cliente),
            "avisos": secao_avisos_celular,
        }[secao]()
    rodape_privacidade(cliente)
    ponte_avisos()


# -----------------------------------------------------------------------------
# Avisos no celular (Web Push) — a página instalada (GitHub Pages) faz a inscrição
# -----------------------------------------------------------------------------
_PONTE_JS = """
export default function(component) {
  const { data, setTriggerValue } = component;
  if (!data || !data.chave || window.top === window) return;
  let enviado = false;
  const ouvir = (e) => {
    if (e.source !== window.top) return;
    const m = e.data || {};
    if (m.tipo === "sp-push-inscricao" && m.dados && !enviado) {
      enviado = true;
      setTriggerValue("inscricao", JSON.stringify(m.dados));
    }
  };
  window.addEventListener("message", ouvir);
  try { window.top.postMessage({tipo: "sp-push", chave: data.chave, forcar: data.forcar || 0}, "*"); } catch (e) {}
  return () => window.removeEventListener("message", ouvir);
}
"""
_ponte = None


def ponte_avisos() -> None:
    """Conversa com a página instalada: recebe a inscrição do aparelho e guarda no e-mail logado."""
    global _ponte
    chave = notificacoes.chave_publica()
    forcar = st.session_state.get("pc_push_forcar", 0)
    if not chave or (st.session_state.get("pc_push_salvo") and not forcar):
        return
    try:
        if _ponte is None:
            _ponte = st.components.v2.component("sp_ponte_avisos", js=_PONTE_JS)
        r = _ponte(data={"chave": chave, "forcar": forcar}, key="pc_ponte_avisos", on_inscricao_change=lambda: None)
        dados = getattr(r, "inscricao", None)
        if dados:
            import json
            try:
                navegador = st.context.headers.get("User-Agent", "")
            except Exception:  # noqa: BLE001
                navegador = ""
            if notificacoes.salvar_inscricao(st.session_state.get("pc_email", ""), json.loads(dados), navegador):
                st.session_state["pc_push_salvo"] = True
                st.toast("Avisos no celular ativados.", icon="🔔")
    except Exception:  # noqa: BLE001
        pass


def _opcao_boletim() -> None:
    """Receber ou não o Boletim Técnico mensal por e-mail."""
    try:
        import boletim
        email = st.session_state.get("pc_email", "")
        if not email:
            return
        recebe = email not in boletim.optout()
        novo = st.toggle("📰 Receber o Boletim Técnico mensal por e-mail", value=recebe, key="pc_boletim",
                         help="Um e-mail por mês com orientações técnicas e a situação do seu prédio.")
        if novo != recebe:
            (boletim.voltar(email) if novo else boletim.sair(email, "portal"))
            st.toast("Combinado! Você vai receber o boletim." if novo else "Pronto, você não recebe mais o boletim.")
    except Exception:  # noqa: BLE001
        pass


def secao_avisos_celular() -> None:
    """Quadrinho 🔔 do menu: ativar/desativar os avisos no celular."""
    _opcao_boletim()
    if not notificacoes.chave_publica():
        st.info("Os avisos no celular ainda estão sendo configurados pela Superposição Engenharia.")
        return
    email = st.session_state.get("pc_email", "")
    n = notificacoes.aparelhos_do_email(email)
    if n:
        st.success(f"Avisos ativados em **{n} aparelho(s)**.")
    st.write("Receba um aviso no celular quando sair documento novo, a visita for marcada, seu pedido for "
             "respondido ou um laudo estiver perto de vencer.")
    if st.button("🔔 Ativar avisos neste celular", type="primary", width="stretch", key="pc_push_ativar"):
        st.session_state["pc_push_forcar"] = st.session_state.get("pc_push_forcar", 0) + 1
        st.session_state.pop("pc_push_salvo", None)
        st.info("Agora toque em **Ativar avisos** na faixa azul que apareceu embaixo e depois em **Permitir**.")
    with st.expander("Não apareceu a faixa?"):
        st.markdown(
            "- Abra o portal pelo **ícone do app instalado** (não pelo navegador). Para instalar: botão "
            "**Instalar**, ou no iPhone: Safari → Compartilhar → **Adicionar à Tela de Início**.\n"
            "- Se você bloqueou as notificações antes: Configurações do celular → **Apps → Portal do Cliente → "
            "Notificações → Permitir**. Depois volte aqui e toque em Ativar de novo.\n"
            "- iPhone: precisa do iOS 16.4 ou mais novo.")
    if n and st.button("Desativar avisos neste e-mail", key="pc_push_off", width="stretch"):
        notificacoes.desativar_email(email)
        st.session_state.pop("pc_push_salvo", None)
        st.rerun()


# -----------------------------------------------------------------------------
# Comunicados e ajuda
# -----------------------------------------------------------------------------
def mural_novos(cliente: str) -> None:
    email = st.session_state.get("pc_email", "")
    try:
        novos = comunicados.do_cliente(cliente, email, so_novos=True)
    except Exception:  # noqa: BLE001
        return
    for c in novos.head(3).itertuples():
        with st.container(border=True):
            a, b = st.columns([5, 1])
            a.markdown(f"📢 **{c.titulo}**\n\n" + (c.texto or "").replace("\n", "  \n"))
            if b.button("Entendi", key=f"pc_com_{c.id}", width="stretch"):
                comunicados.marcar_lido(int(c.id), email)
                st.rerun()


def aba_ajuda(cliente: str) -> None:
    busca = st.text_input("Procure sua dúvida", placeholder="Ex.: validade do laudo, ART, raio",
                          key="pc_ajuda_busca")
    itens = comunicados.buscar(busca) if busca.strip() else comunicados.faq()
    if not itens:
        st.info("Não achei essa dúvida aqui. Pergunte no 💬 Assistente ou mande pelo botão ✉️ Solicitar serviço.")
    for pergunta, resposta in itens:
        with st.expander(pergunta, expanded=bool(busca.strip()) and len(itens) <= 2):
            st.write(resposta)
    try:
        hist = comunicados.do_cliente(cliente, st.session_state.get("pc_email", ""), so_vigentes=False)
    except Exception:  # noqa: BLE001
        hist = pd.DataFrame()
    if not hist.empty:
        st.markdown("#### 📢 Comunicados")
        for c in hist.head(10).itertuples():
            st.markdown(f"**{escape(c.titulo)}** · <small>{br(c.inicio)}</small>  \n{escape(c.texto or '')}",
                        unsafe_allow_html=True)


# -----------------------------------------------------------------------------
# Primeiro acesso guiado
# -----------------------------------------------------------------------------
TOUR = [
    ("📋 Meus serviços", "Acompanhe a etapa de cada serviço, a próxima visita marcada e as fotos dos trabalhos."),
    ("📄 Documentos e 🔧 Pendências", "Laudos, ARTs e relatórios: veja na tela ou baixe tudo em ZIP. Em Pendências "
     "ficam os pontos que o laudo pediu para corrigir — informe o que já foi feito ou peça o orçamento."),
    ("✉️ Pedidos e 🚨 Urgente", "Peça orçamento, visita ou renovação pelo botão Solicitar serviço. Em emergência "
     "(raio no prédio, cabo rompido), use o botão 🚨 Urgente no topo: a equipe é avisada na hora."),
    ("🔔 Avisos no celular", "Instale o portal no celular (botão Instalar, ou no iPhone: Compartilhar → Adicionar à "
     "Tela de Início) e ative os avisos: documento novo, visita marcada, resposta aos pedidos e alerta de temporal."),
]


def _tour_visto(email: str) -> bool:
    try:
        with banco.conectar() as con:
            con.execute("CREATE TABLE IF NOT EXISTS portal_tour (email TEXT PRIMARY KEY, visto_em TEXT)")
            return con.execute("SELECT 1 FROM portal_tour WHERE email = ?", (email,)).fetchone() is not None
    except Exception:  # noqa: BLE001
        return True


def _tour_marcar(email: str) -> None:
    try:
        with banco.conectar() as con:
            con.execute("CREATE TABLE IF NOT EXISTS portal_tour (email TEXT PRIMARY KEY, visto_em TEXT)")
            con.execute("INSERT OR REPLACE INTO portal_tour (email, visto_em) VALUES (?, ?)",
                        (email, pdados.agora()))
    except Exception:  # noqa: BLE001
        pass


def tour_primeiro_acesso() -> bool:
    """Mostra o tour no primeiro acesso. Devolve True enquanto ele estiver na tela."""
    email = st.session_state.get("pc_email", "")
    if st.session_state.get("pc_tour_ok") or _tour_visto(email):
        return False
    passo = st.session_state.get("pc_tour_passo", 0)
    titulo, texto = TOUR[passo]
    with st.container(border=True):
        st.caption(f"Bem-vindo ao Portal do Cliente · {passo + 1} de {len(TOUR)}")
        st.progress((passo + 1) / len(TOUR))
        st.markdown(f"### {titulo}")
        st.write(texto)
        a, b = st.columns(2)
        ultimo = passo == len(TOUR) - 1
        if a.button("Começar a usar" if ultimo else "Próximo →", type="primary", width="stretch", key="pc_tour_prox"):
            if ultimo:
                _tour_marcar(email)
                st.session_state["pc_tour_ok"] = True
            else:
                st.session_state["pc_tour_passo"] = passo + 1
            st.rerun()
        if not ultimo and b.button("Pular", width="stretch", key="pc_tour_pular"):
            _tour_marcar(email)
            st.session_state["pc_tour_ok"] = True
            st.rerun()
    return True


# -----------------------------------------------------------------------------
# Alerta de temporal
# -----------------------------------------------------------------------------
def faixa_temporal(cliente: str) -> None:
    alerta = tempo.alerta_ativo(cliente)
    if not alerta:
        return
    forte = alerta.get("nivel") == "forte"
    with st.container(border=True):
        a, b = st.columns([4, 1])
        a.markdown(f"⛈️ **{'Tempestade forte prevista' if forte else 'Previsão de tempestade com raios'}** em "
                   f"{alerta.get('cidade') or 'sua cidade'} — {alerta.get('quando')}.")
        if b.button("🚨 Chamado urgente", key="pc_urg_temporal", width="stretch"):
            chamado_urgente(cliente)
        with st.expander("O que fazer antes, durante e depois"):
            st.markdown(tempo.DICAS)
            st.caption(tempo.FONTE)


# -----------------------------------------------------------------------------
# Chamado urgente
# -----------------------------------------------------------------------------
@st.dialog("🚨 Chamado urgente", width="large")
def chamado_urgente(cliente: str) -> None:
    email = st.session_state.get("pc_email", "")
    with st.expander("⚠️ O que fazer agora (leia primeiro)", expanded=True):
        st.markdown(urgente.GUIA)
    if not urgente.pode_abrir(email):
        st.warning("Você já abriu vários chamados urgentes hoje. Para falar com a equipe agora, use o WhatsApp "
                   "ou o telefone da empresa.")
        return
    with st.form("pc_urg_form"):
        motivo = st.selectbox("O que aconteceu?", urgente.MOTIVOS)
        local = st.text_input("Onde?", placeholder="Ex.: Bloco B, cobertura; quadro geral do térreo")
        telefone = st.text_input("Telefone para a equipe ligar *", placeholder="(51) 99999-9999")
        descricao = st.text_area("Conte rapidamente", height=90,
                                 placeholder="Ex.: raio às 15h, portão eletrônico e interfone pararam de funcionar")
        fotos = st.file_uploader("Fotos (opcional, tiradas de longe e com segurança)", accept_multiple_files=True,
                                 type=["jpg", "jpeg", "png", "heic", "mp4", "mov"], max_upload_size=recebidos.LIMITE_MB)
        if st.form_submit_button("Enviar chamado urgente", type="primary"):
            digitos = "".join(ch for ch in telefone if ch.isdigit())
            erro = recebidos.validar(fotos or [])
            if len(digitos) < 10:
                st.error("Informe um telefone com DDD para a equipe ligar.")
            elif erro:
                st.error(erro)
            else:
                texto = f"{motivo}\nTelefone para contato: {telefone.strip()}" + (f"\n{descricao.strip()}"
                                                                                  if descricao.strip() else "")
                sol_id = pdados.criar_solicitacao(cliente, email, urgente.TIPO, local, texto)
                if fotos:
                    recebidos.salvar(cliente, email, fotos, f"Chamado urgente nº {sol_id}", sol_id)
                urgente.avisar_empresa(cliente, motivo, local, descricao, telefone.strip(), email, sol_id,
                                       len(fotos or []))
                st.success(f"✅ Chamado nº {sol_id} enviado. A equipe foi avisada agora e vai ligar para "
                           f"{telefone.strip()}. Você acompanha em 🗂️ Minhas solicitações.")


# -----------------------------------------------------------------------------
# WhatsApp, orientações de visita e pendências do laudo
# -----------------------------------------------------------------------------
def botao_whatsapp(cliente: str) -> None:
    try:
        num = "".join(ch for ch in (comunicados.whatsapp() or "") if ch.isdigit())
    except Exception:  # noqa: BLE001
        num = ""
    if len(num) < 10:
        return
    if not num.startswith("55"):
        num = "55" + num
    email = st.session_state.get("pc_email", "")
    try:
        r = pdados.ler("SELECT contato FROM portal_acessos WHERE email = ? AND cliente = ?", (email, cliente))
        contato = r["contato"].iloc[0] if not r.empty and isinstance(r["contato"].iloc[0], str) else ""
    except Exception:  # noqa: BLE001
        contato = ""
    from urllib.parse import quote
    msg = f"Olá! Aqui é {contato.strip() or email}, de {cliente}. Estou no Portal do Cliente e "
    st.link_button("💬 WhatsApp", f"https://wa.me/{num}?text={quote(msg)}", width="stretch",
                   help="Abre o WhatsApp da Superposição Engenharia com a mensagem começada.")


def orientacoes_visita() -> str:
    try:
        import agenda
        return agenda.orientacoes()
    except Exception:  # noqa: BLE001
        return ""


def aba_pendencias(pend: pd.DataFrame, cliente: str) -> None:
    if pend.empty:
        st.info("Nenhuma pendência registrada nos seus laudos. Quando um laudo apontar não conformidades, "
                "elas aparecem aqui para você acompanhar a correção.")
        return
    abertas = pend[pend["informado_em"].isna()]
    informadas = pend[pend["informado_em"].notna()]
    st.caption("Pontos que o último laudo apontou para correção. Marque o que já foi corrigido (com foto, se puder) "
               "para conferirmos na próxima visita, ou peça o orçamento do que falta.")
    if not abertas.empty:
        if st.button(f"📩 Pedir orçamento das {len(abertas)} pendência(s)", type="primary", key="pc_pend_orc"):
            pid = int(abertas["projeto_id"].iloc[0]) if abertas["projeto_id"].notna().any() else None
            registrar_pedido(cliente, "Orçamento de novo serviço", "", pendencias.texto_orcamento(abertas), pid)
    cores = {0: "sp-vencido", 1: "sp-alerta", 2: "sp-ok"}
    for r in abertas.itertuples():
        with st.container(border=True):
            risco = f"<span class='sp-chip {cores.get(r.ordem, 'sp-neutro')}'>Risco {r.risco}</span>" \
                if isinstance(r.risco, str) and r.risco else ""
            st.markdown(f"**{escape(r.titulo or 'Pendência')}** {risco}  \n"
                        f"<small>Laudo {escape(str(r.laudo or ''))}"
                        + (f" · {escape(r.local)}" if isinstance(r.local, str) and r.local else "") + "</small>",
                        unsafe_allow_html=True)
            if isinstance(r.recomendacao, str) and r.recomendacao:
                st.caption(f"O que fazer: {r.recomendacao}")
            with st.popover("✅ Já corrigimos"):
                with st.form(f"pc_pend_{r.id}", clear_on_submit=True):
                    com = st.text_area("Comentário (opcional)", placeholder="Ex.: trocamos o conector em 10/01",
                                       height=80)
                    fotos = st.file_uploader("Fotos (opcional)", accept_multiple_files=True,
                                             type=["jpg", "jpeg", "png", "heic", "pdf"],
                                             max_upload_size=recebidos.LIMITE_MB)
                    if st.form_submit_button("Informar correção", type="primary"):
                        erro = recebidos.validar(fotos or [])
                        if erro:
                            st.error(erro)
                        else:
                            pendencias.informar_corrigida(
                                int(r.id), cliente, st.session_state.get("pc_email", ""), com, fotos or [],
                                lambda t, l, d, p: registrar_pedido(cliente, t, l, d, p))
                            st.rerun()
    if not informadas.empty:
        st.markdown("**Correções informadas** — conferimos na próxima visita")
        for r in informadas.itertuples():
            st.markdown(f"🕓 {escape(r.titulo or '')}"
                        + (f" · {escape(r.local)}" if isinstance(r.local, str) and r.local else "")
                        + f" · informado em {br(r.informado_em)}", unsafe_allow_html=True)


def aba_servicos(projetos: pd.DataFrame, cliente: str) -> None:
    visitas = linha_tempo.proximas_visitas(cliente)
    for v in visitas.head(3).itertuples():
        hora = f" às {v.hora_ini}" if isinstance(v.hora_ini, str) and v.hora_ini else ""
        st.info(f"🗓️ **Próxima visita:** {v.tipo} em **{br(v.data)}**{hora}"
                + (f" · {v.local}" if isinstance(v.local, str) and v.local else ""))
    if not visitas.empty:
        with st.expander("📝 O que preparar para a visita"):
            st.markdown(orientacoes_visita().replace("\n", "  \n"))
    galeria_fotos(cliente)
    convite_avaliacao(projetos)
    if projetos.empty:
        st.info("Nenhum serviço disponível no portal ainda.")
        return
    for p in projetos.itertuples():
        with st.container(border=True):
            titulo = (p.descricao or "").strip() or p.tipo_servico
            un = getattr(p, "unidade", None)
            st.markdown(f"**{titulo}**" + (f" · 📍 {un}" if isinstance(un, str) and un.strip() else ""))
            st.caption(f"{p.tipo_servico} · início em {br(p.data_inicio)}")
            etapa = p.etapa if p.etapa in pdados.ETAPAS else "Em execução"
            passo = pdados.ETAPAS.index(etapa) + 1
            st.progress(passo / len(pdados.ETAPAS), text=f"Etapa: **{etapa}**  ({passo} de {len(pdados.ETAPAS)})")
            if p.previsao and etapa != "Concluído":
                st.caption(f"Previsão de conclusão: {br(p.previsao)}")
            if p.recado:
                st.info(p.recado)
            linha_do_tempo(int(p.id))


def convite_avaliacao(projetos: pd.DataFrame) -> None:
    """Para quem já tem serviço concluído: convite discreto para avaliar no Google."""
    try:
        import avaliacoes
        url = avaliacoes.link()
    except Exception:  # noqa: BLE001
        return
    if url and not projetos.empty and (projetos["etapa"] == "Concluído").any():
        st.markdown(f"<div class='sp-aval'>⭐ Ficou satisfeito com o nosso trabalho? Sua avaliação no Google ajuda "
                    f"muito outras empresas a nos encontrar. <a href='{escape(url)}' target='_blank'>Avaliar no Google</a>"
                    "</div>", unsafe_allow_html=True)


def linha_do_tempo(projeto_id: int) -> None:
    ev = linha_tempo.eventos(projeto_id, so_visiveis=True)
    if ev.empty:
        return
    def itens(df):
        return "".join(
            f"<div class='sp-ev'><span class='sp-ev-data'>{br(e.data)}</span><b>{escape(str(e.titulo))}</b>"
            + (f"<br><small>{escape(str(e.descricao))}</small>" if isinstance(e.descricao, str) and e.descricao else "")
            + "</div>" for e in df.itertuples())
    st.markdown(f"<div class='sp-linha'>{itens(ev.head(4))}</div>", unsafe_allow_html=True)
    if len(ev) > 4:
        with st.expander(f"Ver histórico completo ({len(ev)} registros)"):
            st.markdown(f"<div class='sp-linha'>{itens(ev.iloc[4:])}</div>", unsafe_allow_html=True)


def galeria_fotos(cliente: str) -> None:
    fotos = linha_tempo.fotos(cliente)
    if fotos.empty:
        return
    with st.expander(f"📷 Fotos dos serviços ({len(fotos)})"):
        chave = f"pc_fotos_{cliente}"
        if chave not in st.session_state:
            if not st.button("Carregar fotos", key="pc_fotos_btn"):
                return
            imagens = []
            for f in fotos.head(24).itertuples():
                try:
                    imagens.append((f.nome, pdados.baixar_documento(f.drive_id, "drive", cliente)))
                except Exception:  # noqa: BLE001
                    pass
            st.session_state[chave] = imagens
        imagens = [i for i in st.session_state[chave] if i[1]]
        cols = st.columns(3)
        for n, (nome, dados) in enumerate(imagens):
            try:
                cols[n % 3].image(dados, caption=nome, width="stretch")
            except Exception:  # noqa: BLE001 — formato que o navegador não mostra (ex.: HEIC)
                cols[n % 3].caption(f"📄 {nome} (baixe em Documentos)")


def aba_documentos(docs: pd.DataFrame, cliente: str) -> None:
    if docs.empty:
        st.info("Nenhum documento disponível ainda. Assim que laudos, ARTs ou relatórios forem liberados, "
                "eles aparecem aqui.")
        return
    tipos = ["Todos"] + sorted(docs["tipo"].dropna().unique().tolist())
    f1, f2 = st.columns([3, 1])
    with f1:
        filtro = st.radio("Tipo", tipos, horizontal=True, label_visibility="collapsed")
    if filtro != "Todos":
        docs = docs[docs["tipo"] == filtro]
    lista = [(d.id, d.origem, d.arquivo_nome or f"{d.nome}.pdf", d.tipo or "Documentos") for d in docs.itertuples()]
    f2.download_button(f"📦 Baixar {'todos' if filtro == 'Todos' else 'estes'} (ZIP)",
                       data=lambda l=tuple(lista): zip_documentos(l, cliente),
                       file_name=f"Documentos - {cliente}{'' if filtro == 'Todos' else ' - ' + filtro}.zip",
                       mime="application/zip", key=f"pc_zip_{filtro}", width="stretch")
    for proj, grupo in docs.groupby("projeto", sort=False, dropna=False):
        titulo = proj.strip() if isinstance(proj, str) else ""
        st.markdown(f"**{titulo or grupo['tipo_servico'].iloc[0] or 'Documentos'}**")
        for d in grupo.itertuples():
            c1, c3, c2 = st.columns([4, 1, 1])
            c1.markdown(f"📄 {d.nome}  \n<small>{d.tipo or 'Documento'} · {br(d.enviado_em)} · "
                        f"{tamanho(d.tamanho)}</small>", unsafe_allow_html=True)
            if _tem_previa(d.mime, d.arquivo_nome):
                if c3.button("Ver", key=f"pc_ver_{d.id}", width="stretch"):
                    ver_documento(str(d.id), d.origem, cliente, d.nome, d.mime or "", d.arquivo_nome or "")
            c2.download_button("Baixar", data=lambda i=d.id, o=d.origem: pdados.baixar_documento(i, o, cliente),
                               file_name=d.arquivo_nome or f"{d.nome}.pdf", mime=d.mime or "application/pdf",
                               key=f"pc_doc_{d.id}", width="stretch")
        st.divider()


# -----------------------------------------------------------------------------
# Prévia de documentos e ZIP
# -----------------------------------------------------------------------------
PREVIA_PAGINAS = 12


def _tipo_arquivo(mime: str | None, nome: str | None) -> str:
    m, n = (mime or "").lower(), (nome or "").lower()
    if "pdf" in m or n.endswith(".pdf"):
        return "pdf"
    if m.startswith("image/") or n.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
        return "imagem"
    return ""


def _tem_previa(mime, nome) -> bool:
    return bool(_tipo_arquivo(mime, nome))


@st.cache_data(ttl=900, max_entries=12, show_spinner=False)
def _paginas_pdf(doc_id: str, origem: str, cliente: str) -> tuple[list[bytes], int]:
    import pypdfium2 as pdfium

    conteudo = pdados.baixar_documento(doc_id, origem, cliente)
    if not conteudo:
        return [], 0
    pdf = pdfium.PdfDocument(conteudo)
    total = len(pdf)
    imagens = []
    for i in range(min(total, PREVIA_PAGINAS)):
        pagina = pdf[i]
        largura = pagina.get_width() or 595
        img = pagina.render(scale=min(2.0, 1100 / largura)).to_pil().convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
        imagens.append(buf.getvalue())
    pdf.close()
    return imagens, total


@st.dialog("Documento", width="large")
def ver_documento(doc_id: str, origem: str, cliente: str, nome: str, mime: str, arquivo: str) -> None:
    st.markdown(f"**{nome}**")
    tipo = _tipo_arquivo(mime, arquivo)
    with st.spinner("Abrindo..."):
        if tipo == "imagem":
            conteudo = pdados.baixar_documento(doc_id, origem, cliente)
            if conteudo:
                st.image(conteudo, width="stretch")
            else:
                st.warning("Não foi possível abrir este arquivo agora.")
            return
        try:
            paginas, total = _paginas_pdf(doc_id, origem, cliente)
        except Exception:  # noqa: BLE001
            paginas, total = [], 0
    if not paginas:
        st.warning("Não foi possível mostrar a prévia deste arquivo. Use o botão Baixar.")
        return
    for i, img in enumerate(paginas, 1):
        st.image(img, caption=f"Página {i} de {total}", width="stretch")
    if total > len(paginas):
        st.info(f"Mostrando as {len(paginas)} primeiras páginas de {total}. Baixe o arquivo para ver tudo.")


def zip_documentos(lista: tuple, cliente: str) -> bytes:
    """ZIP com os documentos (pastas por tipo). Cada arquivo é conferido como do cliente logado."""
    buf = io.BytesIO()
    usados: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for doc_id, origem, nome, tipo in lista:
            try:
                conteudo = pdados.baixar_documento(str(doc_id), origem, cliente)
            except Exception:  # noqa: BLE001
                conteudo = b""
            if not conteudo:
                continue
            caminho = f"{tipo}/{nome}".replace("\\", "-")
            base, ext = (caminho.rsplit(".", 1) + [""])[:2] if "." in nome else (caminho, "")
            n = 2
            while caminho.lower() in usados:
                caminho = f"{base} ({n}).{ext}" if ext else f"{base} ({n})"
                n += 1
            usados.add(caminho.lower())
            z.writestr(caminho, conteudo)
    return buf.getvalue()


def aba_vencimentos(com_validade: pd.DataFrame, cliente: str) -> None:
    if com_validade.empty:
        st.info("Nenhum laudo com data de validade cadastrada.")
        return
    st.caption("Validade dos laudos e inspeções. Peça a renovação com antecedência para não ficar sem documento válido.")
    for p in com_validade.sort_values("validade_ate").itertuples():
        situacao, dias = pdados.situacao_validade(p.validade_ate)
        chip = {"vencido": ("sp-vencido", f"Vencido há {abs(dias)} dias"),
                "vence_em_breve": ("sp-alerta", f"Vence em {dias} dias"),
                "em_dia": ("sp-ok", f"Em dia · faltam {dias} dias")}.get(situacao, ("sp-neutro", "Sem data"))
        with st.container(border=True):
            c1, c2 = st.columns([3, 1])
            c1.markdown(f"**{(p.descricao or '').strip() or p.tipo_servico}**  \nVálido até **{br(p.validade_ate)}**  "
                        f"<span class='sp-chip {chip[0]}'>{chip[1]}</span>", unsafe_allow_html=True)
            if situacao in ("vencido", "vence_em_breve"):
                if c2.button("Solicitar renovação", key=f"pc_ren_{p.id}", type="primary", width="stretch"):
                    desc = f"Renovação de: {(p.descricao or p.tipo_servico).strip()} (válido até {br(p.validade_ate)})"
                    registrar_pedido(cliente, "Renovação de laudo", "", desc, int(p.id))


def registrar_pedido(cliente: str, tipo: str, local: str, descricao: str, projeto_id: int | None = None) -> int:
    email = st.session_state.get("pc_email", "")
    sol_id = pdados.criar_solicitacao(cliente, email, tipo, local, descricao, projeto_id)
    try:
        email_envio.avisar_solicitacao(cliente, email, tipo, local, descricao)
    except Exception:
        pass  # o pedido já está salvo; o aviso por e-mail é só um extra
    st.success("Pedido enviado! A Superposição Engenharia vai responder por aqui e pelo seu e-mail.")
    return sol_id


def aba_solicitar(cliente: str, projetos: pd.DataFrame) -> None:
    with st.container(border=True):
        a, b = st.columns([3, 1])
        a.markdown("**🚨 Emergência?** Raio no prédio, cabo de descida rompido, queda de energia após tempestade — "
                   "abra um chamado urgente e avisamos a equipe na hora.")
        if b.button("Chamado urgente", type="primary", width="stretch", key="pc_urg_aba"):
            chamado_urgente(cliente)
    st.caption("Peça um orçamento, uma visita técnica ou relate algo que precisa de atenção.")
    with st.form("form_solicitar", clear_on_submit=True):
        tipo = st.selectbox("O que você precisa?", pdados.TIPOS_SOLICITACAO)
        local = st.text_input("Local / unidade", placeholder="Ex.: Bloco B, Unidade Canoas, endereço da obra")
        descricao = st.text_area("Descreva o pedido", height=140,
                                 placeholder="Ex.: Precisamos do laudo de SPDA do prédio novo até março.")
        anexos = st.file_uploader("Anexos (opcional): fotos, planta, laudo anterior", accept_multiple_files=True,
                                  type=recebidos.EXTENSOES, max_upload_size=recebidos.LIMITE_MB,
                                  help=f"Até {recebidos.MAX_POR_ENVIO} arquivos de {recebidos.LIMITE_MB} MB cada.")
        if st.form_submit_button("Enviar pedido", type="primary"):
            erro = recebidos.validar(anexos or [])
            if len(descricao.strip()) < 10:
                st.error("Descreva o pedido com um pouco mais de detalhe.")
            elif erro:
                st.error(erro)
            else:
                sol_id = registrar_pedido(cliente, tipo, local, descricao)
                if anexos:
                    recebidos.salvar(cliente, st.session_state.get("pc_email", ""), anexos,
                                     f"Anexo do pedido: {tipo}", sol_id)


def aba_enviar(cliente: str) -> None:
    st.caption("Envie para a Superposição Engenharia plantas, laudos anteriores, fotos, contas de energia ou "
               "qualquer documento que ajude no serviço.")
    with st.form("form_enviar_docs", clear_on_submit=True):
        arquivos = st.file_uploader("Arquivos", accept_multiple_files=True, type=recebidos.EXTENSOES, max_upload_size=recebidos.LIMITE_MB,
                                    help=f"Até {recebidos.MAX_POR_ENVIO} arquivos de {recebidos.LIMITE_MB} MB cada.")
        obs = st.text_input("Sobre o que são esses arquivos? (opcional)",
                            placeholder="Ex.: Planta do bloco B e laudo de 2023")
        if st.form_submit_button("Enviar arquivos", type="primary"):
            erro = recebidos.validar(arquivos or [])
            if not arquivos:
                st.error("Escolha pelo menos um arquivo.")
            elif erro:
                st.error(erro)
            else:
                email = st.session_state.get("pc_email", "")
                n = recebidos.salvar(cliente, email, arquivos, obs)
                recebidos.avisar_empresa(cliente, email, [a.name for a in arquivos], obs)
                st.success(f"{n} arquivo(s) enviado(s). Obrigado!")
    enviados = recebidos.do_cliente(cliente)
    if not enviados.empty:
        st.markdown("**Arquivos que você já enviou**")
        for d in enviados.itertuples():
            st.markdown(f"📎 {escape(d.nome)} <small>· {br(d.recebido_em)} · {tamanho(d.tamanho)}"
                        f"{' · recebido pela equipe ✔' if d.visto else ''}</small>", unsafe_allow_html=True)


def tela_privacidade() -> None:
    topo()
    st.markdown("### 🔒 Antes de continuar")
    st.caption("No primeiro acesso, pedimos que você leia como tratamos os seus dados (LGPD).")
    aviso, termos = lgpd.textos()
    with st.container(height=380, border=True):
        st.markdown("#### Aviso de Privacidade")
        st.markdown(aviso)
        st.markdown(termos)
    ok = st.checkbox("Li e concordo com o Aviso de Privacidade e os Termos de Uso do portal.", key="pc_lgpd_ok")
    a, b = st.columns(2)
    if a.button("Aceitar e entrar", type="primary", disabled=not ok, width="stretch"):
        try:
            navegador = st.context.headers.get("User-Agent", "")
        except Exception:  # noqa: BLE001
            navegador = ""
        lgpd.registrar_aceite(st.session_state.get("pc_email", ""), navegador)
        st.rerun()
    if b.button("Sair", width="stretch", key="pc_lgpd_sair"):
        sair()
        st.rerun()


def rodape_privacidade(cliente: str) -> None:
    email = st.session_state.get("pc_email", "")
    st.divider()
    with st.expander("🔒 Privacidade e seus dados (LGPD)"):
        aviso, termos = lgpd.textos()
        st.markdown(aviso)
        st.markdown(termos)
        st.caption(f"Você aceitou a versão {lgpd.VERSAO} deste aviso.")
        recusa = st.toggle("Não quero receber e-mails opcionais (pedidos de avaliação)", value=lgpd.sem_opcionais(email),
                           key="pc_lgpd_opc", help="Os avisos sobre seus serviços e vencimentos continuam chegando.")
        if recusa != lgpd.sem_opcionais(email):
            lgpd.definir_opcionais(email, recusa)
            st.toast("Preferência salva.", icon="🔒")
        with st.form("pc_lgpd_pedido", clear_on_submit=True):
            tipo = st.selectbox("Exercer um direito", ["Acesso / cópia dos meus dados", "Correção de dados",
                                                       "Exclusão ou anonimização", "Portabilidade",
                                                       "Informação sobre compartilhamento", "Outro assunto de privacidade"])
            detalhe = st.text_input("Detalhe (opcional)")
            if st.form_submit_button("Enviar pedido"):
                registrar_pedido(cliente, "Outro", "", f"LGPD — {tipo}. Titular: {email}. {detalhe}".strip())


def aba_assistente(cliente: str, projetos: pd.DataFrame, docs: pd.DataFrame) -> None:
    import assistente
    chave = f"pc_chat_{cliente}"
    hist = st.session_state.setdefault(chave, [])
    pendente = st.session_state.pop("pc_chat_pergunta", None)
    if pendente:                                   # responde antes de desenhar a conversa
        with st.spinner("…"):
            resp = assistente.responder(pendente, hist, assistente.contexto(cliente, projetos, docs))
        hist += [{"role": "user", "content": pendente}, {"role": "assistant", "content": resp}]
        st.session_state["pc_chat_ultima"] = pendente
    st.caption("Pergunte sobre a validade dos seus laudos, o andamento dos serviços, a próxima visita, "
               "documentos, ARTs e seus pedidos.")
    for m in hist:
        with st.chat_message(m["role"], avatar="⚡" if m["role"] == "assistant" else "👤"):
            st.markdown(m["content"])
    if not hist:
        sugestoes = ["Quando vence meu laudo?", "Como está o andamento?", "Quando é a próxima visita?",
                     "Quais documentos tenho?"]
        cols = st.columns(2)
        for k, sug in enumerate(sugestoes):
            if cols[k % 2].button(sug, key=f"pc_sug_{k}", width="stretch"):
                st.session_state["pc_chat_pergunta"] = sug
                st.rerun()
    ultima = st.session_state.get("pc_chat_ultima")
    if hist and ultima and st.button("📨 Enviar minha última pergunta para a equipe", key="pc_chat_enviar"):
        registrar_pedido(cliente, "Dúvida", "", f"Pergunta pelo assistente do portal: {ultima}")
        st.session_state.pop("pc_chat_ultima", None)
    pergunta = st.chat_input("Escreva sua pergunta", key="pc_chat_input")
    if pergunta:
        st.session_state["pc_chat_pergunta"] = pergunta
        st.rerun()


def aba_solicitacoes(cliente: str) -> None:
    sol = pdados.solicitacoes_do_cliente(cliente)
    if sol.empty:
        st.info("Você ainda não fez nenhum pedido pelo portal.")
        return
    cores = {"Nova": "sp-neutro", "Em análise": "sp-alerta", "Orçamento enviado": "sp-alerta",
             "Agendada": "sp-ok", "Concluída": "sp-ok", "Cancelada": "sp-vencido"}
    for s in sol.itertuples():
        with st.container(border=True):
            st.markdown(f"**{s.tipo}** · {br(s.criado_em)}  <span class='sp-chip {cores.get(s.status, 'sp-neutro')}'>"
                        f"{s.status}</span>", unsafe_allow_html=True)
            if s.local:
                st.caption(f"Local: {s.local}")
            st.write(s.descricao)
            if s.resposta:
                st.info(f"**Resposta da Superposição:** {s.resposta}")


# =============================================================================
def main() -> None:
    try:
        pdados.preparar()
    except Exception:
        topo()
        st.error("O portal está temporariamente indisponível. Tente novamente em alguns minutos.")
        return
    if st.session_state.get("pc_logado"):
        area_cliente()
    else:
        tela_entrada()


main()
