"""
urgente.py — Chamado urgente do Portal do Cliente (raio no prédio, descida rompida, queda de energia...).

* O cliente abre o chamado pelo botão 🚨 do portal, com telefone e fotos.
* Vira uma solicitação "🚨 Urgente", que fica no topo da lista do sistema e na barra lateral.
* Avisos para a empresa, na hora:
    - e-mail com [URGENTE] no assunto (AVISOS_PARA ou o e-mail de envio);
    - notificação no celular pelo app gratuito ntfy, se NTFY_TOPICO estiver nos Secrets do portal
      (vai só o nome do cliente e o tipo do problema — os detalhes ficam no sistema e no e-mail).
"""
from __future__ import annotations

import secrets
from datetime import date, datetime

import banco

TIPO = "🚨 Urgente"
MOTIVOS = ["O prédio foi atingido por um raio", "Cabo de descida do para-raios rompido ou solto",
           "Captor / haste / mastro caído ou danificado", "Queda de energia ou equipamentos queimados após tempestade",
           "Cheiro de queimado, faísca ou aquecimento em quadro elétrico", "Outro problema urgente"]
LIMITE_DIA = 3

GUIA = """**Enquanto a equipe não chega:**
- Afaste as pessoas da área atingida e não suba no telhado.
- Não toque em cabos, descidas, hastes ou quadros danificados.
- Fogo, fumaça ou cheiro forte de queimado: ligue para os **Bombeiros (193)**.
- Pessoa atingida por choque: ligue para o **SAMU (192)** e não toque nela antes de a energia ser desligada.
- Fio da rede da rua caído ou poste danificado: avise a **distribuidora de energia**.
- Se for seguro, fotografe de longe — ajuda a equipe a chegar preparada."""


def abertos() -> int:
    try:
        with banco.conectar() as con:
            return con.execute("SELECT COUNT(*) FROM solicitacoes WHERE tipo = ? AND status IN ('Nova', 'Em análise')",
                               (TIPO,)).fetchone()[0]
    except Exception:  # noqa: BLE001
        return 0


def pode_abrir(email: str) -> bool:
    try:
        with banco.conectar() as con:
            n = con.execute("SELECT COUNT(*) FROM solicitacoes WHERE tipo = ? AND email = ? AND criado_em >= ?",
                            (TIPO, email, date.today().isoformat())).fetchone()[0]
        return n < LIMITE_DIA
    except Exception:  # noqa: BLE001
        return True


def topico() -> str | None:
    return banco._segredo("NTFY_TOPICO")


def sugerir_topico() -> str:
    return "superposicao-urgente-" + secrets.token_urlsafe(12).replace("_", "").replace("-", "").lower()[:14]


def enviar_ntfy(titulo: str, texto: str, prioridade: str = "urgent") -> bool:
    top = topico()
    if not top:
        return False
    import base64
    import requests
    servidor = (banco._segredo("NTFY_SERVIDOR") or "https://ntfy.sh").rstrip("/")
    # cabeçalhos HTTP só aceitam ASCII: o título com acento vai codificado (RFC 2047, aceito pelo ntfy)
    titulo_cod = "=?UTF-8?B?" + base64.b64encode(titulo.encode("utf-8")).decode() + "?="
    cab = {"Title": titulo_cod, "Priority": prioridade, "Tags": "rotating_light"}
    url = banco._segredo("SISTEMA_URL")
    if url:
        cab["Click"] = url
    try:
        r = requests.post(f"{servidor}/{top}", data=texto.encode("utf-8"), headers=cab, timeout=10)
        return r.ok
    except Exception:  # noqa: BLE001
        return False


def avisar_empresa(cliente: str, motivo: str, local: str, descricao: str, telefone: str, email: str,
                   sol_id: int | None, n_fotos: int = 0) -> dict:
    """Manda e-mail e notificação no celular. Devolve o que deu certo."""
    import email_envio
    feito = {"email": False, "celular": False}
    hora = datetime.now().strftime("%d/%m %H:%M")
    try:
        destino = banco._segredo("AVISOS_PARA") or banco._segredo("SMTP_USUARIO")
        if destino and email_envio.configurado():
            email_envio.enviar(
                destino, f"[URGENTE] {cliente} — {motivo}",
                f"🚨 CHAMADO URGENTE pelo Portal do Cliente ({hora})\n\nCliente: {cliente}\nProblema: {motivo}\n"
                f"Local: {local or '—'}\nTelefone para contato: {telefone}\nE-mail: {email}\n\n{descricao or ''}\n\n"
                + (f"{n_fotos} foto(s) em 📥 Documentos recebidos.\n" if n_fotos else "")
                + f"Solicitação nº {sol_id or '—'} — responda pelo sistema: 🌐 Portal do cliente → 📨 Solicitações.")
            feito["email"] = True
    except Exception:  # noqa: BLE001
        pass
    feito["celular"] = enviar_ntfy(f"Chamado urgente - {cliente}", f"{motivo} ({hora}). Ligue para o cliente: "
                                   "o telefone está no e-mail e no sistema.")
    return feito
