"""
email_envio.py — Envio de e-mails (código de acesso do portal e avisos de solicitações).

Configuração nos Secrets do Streamlit (exemplo com Gmail + "senha de app"):
    SMTP_SERVIDOR  = "smtp.gmail.com"
    SMTP_PORTA     = "465"
    SMTP_USUARIO   = "seu-email@gmail.com"
    SMTP_SENHA     = "senha de app de 16 letras"
    SMTP_REMETENTE = "Superposição Engenharia <seu-email@gmail.com>"   (opcional)
    RESPONDER_PARA = "contato@suaempresa.com.br"   (opcional: para onde vão as respostas dos clientes)
    AVISOS_PARA    = "e-mail que recebe os avisos de novas solicitações" (opcional)
"""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parseaddr

import banco


def configurado() -> bool:
    return bool(banco._segredo("SMTP_USUARIO") and banco._segredo("SMTP_SENHA"))


def enviar(para: str, assunto: str, texto: str, html: str | None = None,
           anexos: list[tuple[str, bytes, str]] | None = None) -> None:
    """anexos: lista de (nome do arquivo, conteúdo, tipo mime)."""
    servidor = banco._segredo("SMTP_SERVIDOR") or "smtp.gmail.com"
    porta = int(banco._segredo("SMTP_PORTA") or 465)
    usuario = banco._segredo("SMTP_USUARIO")
    senha = (banco._segredo("SMTP_SENHA") or "").replace(" ", "")
    remetente = banco._segredo("SMTP_REMETENTE") or formataddr(("Superposição Engenharia", usuario))

    msg = EmailMessage()
    msg["Subject"] = assunto
    msg["From"] = remetente
    msg["To"] = para
    msg["Reply-To"] = banco._segredo("RESPONDER_PARA") or parseaddr(remetente)[1] or usuario
    msg.set_content(texto)
    if html:
        msg.add_alternative(html, subtype="html")
    for nome, conteudo, mime in anexos or []:
        principal, _, sub = (mime or "application/octet-stream").partition("/")
        msg.add_attachment(conteudo, maintype=principal, subtype=sub or "octet-stream", filename=nome)

    contexto = ssl.create_default_context()
    if porta == 465:
        with smtplib.SMTP_SSL(servidor, porta, context=contexto, timeout=30) as s:
            s.login(usuario, senha)
            s.send_message(msg)
    else:
        with smtplib.SMTP(servidor, porta, timeout=30) as s:
            s.starttls(context=contexto)
            s.login(usuario, senha)
            s.send_message(msg)


def enviar_codigo(para: str, codigo: str) -> None:
    texto = (f"Seu código de acesso ao Portal do Cliente da Superposição Engenharia é: {codigo}\n\n"
             "Ele vale por 10 minutos e só pode ser usado uma vez.\n"
             "Se você não pediu este código, ignore este e-mail.")
    html = f"""<div style="font-family:Arial,sans-serif;max-width:480px">
<h2 style="color:#1a1a1a">⚡ Superposição Engenharia</h2>
<p>Seu código de acesso ao <b>Portal do Cliente</b>:</p>
<p style="font-size:32px;letter-spacing:6px;font-weight:bold;background:#f3f3f3;padding:12px 16px;
display:inline-block;border-radius:8px">{codigo}</p>
<p style="color:#555">Vale por 10 minutos e só pode ser usado uma vez.<br>
Se você não pediu este código, ignore este e-mail.</p></div>"""
    enviar(para, f"Seu código de acesso: {codigo}", texto, html)


def avisar_solicitacao(cliente: str, email: str, tipo: str, local: str, descricao: str) -> None:
    destino = banco._segredo("AVISOS_PARA") or banco._segredo("SMTP_USUARIO")
    if not destino:
        return
    texto = (f"Nova solicitação no Portal do Cliente\n\nCliente: {cliente}\nE-mail: {email}\nTipo: {tipo}\n"
             f"Local: {local}\n\n{descricao}\n\nResponda pelo sistema interno, na tela Portal do cliente.")
    enviar(destino, f"[Portal] {tipo} — {cliente}", texto)


def para_empresa() -> str | None:
    """Endereço que recebe os avisos internos (AVISOS_PARA, ou o próprio e-mail de envio)."""
    return banco._segredo("AVISOS_PARA") or banco._segredo("SMTP_USUARIO")
