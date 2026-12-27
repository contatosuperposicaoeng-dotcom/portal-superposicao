"""
assistente.py — Assistente do Portal do Cliente.

Responde dúvidas do cliente usando SÓ os dados dele (serviços, etapas, documentos, validades,
próximas visitas e pedidos). Funciona de dois jeitos:

* Sem configuração: respostas prontas para as perguntas mais comuns (vencimento, documentos,
  próxima visita, andamento, ART, renovação, orçamento).
* Com ANTHROPIC_API_KEY nos Secrets do portal: usa IA (Claude) para entender perguntas livres,
  sempre limitada aos dados do cliente logado. Modelo em ASSISTENTE_MODELO (opcional).

Se não souber responder, oferece encaminhar a pergunta para a equipe (vira um pedido no sistema).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime

import pandas as pd
import requests

import banco

MODELO_PADRAO = "claude-haiku-5-5"
NAO_SEI = ("Não encontrei essa informação nos seus dados. Posso encaminhar sua pergunta para a equipe da "
           "Superposição Engenharia — é só clicar em **Enviar minha última pergunta para a equipe** abaixo.")


def _br(v) -> str:
    try:
        return datetime.fromisoformat(str(v)[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return "—"


def _norm(t: str) -> str:
    t = "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t)


def contexto(cliente: str, projetos: pd.DataFrame, docs: pd.DataFrame) -> dict:
    import linha_tempo
    import portal_dados as pdados
    visitas = linha_tempo.proximas_visitas(cliente)
    sol = pdados.solicitacoes_do_cliente(cliente)
    return dict(cliente=cliente, projetos=projetos, docs=docs, visitas=visitas, sol=sol)


def _titulo(p) -> str:
    return (p.descricao or "").strip() or p.tipo_servico or "Serviço"


def resposta_pronta(pergunta: str, c: dict) -> str | None:
    """Respostas para as perguntas comuns, montadas direto dos dados. None se não reconhecer."""
    import portal_dados as pdados
    q = _norm(pergunta)
    proj, docs = c["projetos"], c["docs"]

    if any(k in q for k in ("venc", "validade", "valido", "renov", "expira", "proxima inspecao")):
        com = proj[proj["validade_ate"].fillna("") != ""]
        if com.empty:
            return "Ainda não há laudo com data de validade cadastrada no seu portal."
        linhas = []
        for p in com.sort_values("validade_ate").itertuples():
            sit, dias = pdados.situacao_validade(p.validade_ate)
            extra = {"vencido": f" — **vencido há {abs(dias)} dias**", "vence_em_breve": f" — vence em {dias} dias"}.get(sit, "")
            linhas.append(f"- **{_titulo(p)}**: válido até {_br(p.validade_ate)}{extra}")
        fim = ("\n\nPara renovar, use o botão **Solicitar renovação** no botão 📅 Vencimentos."
               if any(pdados.situacao_validade(v)[0] in ("vencido", "vence_em_breve") for v in com["validade_ate"]) else "")
        return "Validade dos seus laudos:\n" + "\n".join(linhas) + fim

    if any(k in q for k in ("visita", "quando voces vem", "quando vao vir", "agend", "dia da")):
        v = c["visitas"]
        if v is None or v.empty:
            return "Não há visita agendada no momento. Se precisar, peça uma no botão ✉️ Solicitar serviço."
        return "Próximas visitas:\n" + "\n".join(
            f"- {r.tipo} em **{_br(r.data)}**" + (f" às {r.hora_ini}" if isinstance(r.hora_ini, str) and r.hora_ini else "")
            for r in v.head(5).itertuples())

    if any(k in q for k in ("orcamento", "preco", "quanto custa", "valor", "proposta", "cotacao")):
        return ("Para orçamentos, use o botão ✉️ **Solicitar serviço** e descreva o que precisa (pode anexar fotos e plantas). "
                "A equipe responde por lá e por e-mail.")

    if re.search(r"\bart\b", q):
        arts = docs[docs["tipo"].fillna("").str.upper().str.contains("ART")] if not docs.empty else docs
        if arts.empty:
            return "Ainda não há ART publicada no seu portal. Assim que for registrada, ela aparece no botão 📄 Documentos."
        return "ARTs disponíveis (botão 📄 Documentos):\n" + "\n".join(f"- {d.nome} ({_br(d.enviado_em)})"
                                                                     for d in arts.head(10).itertuples())

    if any(k in q for k in ("laudo", "documento", "relatorio", "pdf", "baixar", "arquivo", "projeto executivo")):
        if docs.empty:
            return "Ainda não há documentos publicados. Quando o laudo ou relatório for liberado, ele aparece no botão 📄 Documentos."
        return (f"Você tem {len(docs)} documento(s) no botão 📄 Documentos. Os mais recentes:\n" +
                "\n".join(f"- {d.nome} — {d.tipo or 'Documento'} ({_br(d.enviado_em)})" for d in docs.head(6).itertuples()))

    if any(k in q for k in ("andamento", "status", "etapa", "pronto", "previs", "quando fica", "como esta", "situacao")):
        if proj.empty:
            return "Não há serviços cadastrados no seu portal ainda."
        linhas = []
        for p in proj.itertuples():
            prev = f" (previsão {_br(p.previsao)})" if isinstance(p.previsao, str) and p.previsao and p.etapa != "Concluído" else ""
            linhas.append(f"- **{_titulo(p)}**: {p.etapa or 'Em execução'}{prev}")
        return "Andamento dos seus serviços:\n" + "\n".join(linhas)

    if any(k in q for k in ("pedido", "solicitac", "chamado", "respond")):
        s = c["sol"]
        if s is None or s.empty:
            return "Você ainda não fez pedidos pelo portal."
        return "Seus pedidos mais recentes:\n" + "\n".join(
            f"- {r.tipo} de {_br(r.criado_em)}: **{r.status}**" for r in s.head(5).itertuples())

    if any(k in q for k in ("oi", "ola", "bom dia", "boa tarde", "boa noite")) and len(q) < 25:
        return ("Olá! Posso informar a **validade dos seus laudos**, o **andamento dos serviços**, a **próxima visita**, "
                "seus **documentos e ARTs** e seus **pedidos**. O que você quer saber?")
    return None


def _texto_dados(c: dict) -> str:
    """Resumo em texto dos dados do cliente, para a IA responder só com isso."""
    linhas = [f"Cliente: {c['cliente']}", f"Data de hoje: {date.today():%d/%m/%Y}", "", "SERVIÇOS:"]
    for p in c["projetos"].itertuples():
        linhas.append(f"- {_titulo(p)} | tipo: {p.tipo_servico} | início {_br(p.data_inicio)} | etapa: {p.etapa} | "
                      f"previsão: {_br(p.previsao) if isinstance(p.previsao, str) and p.previsao else '—'} | "
                      f"validade do laudo: {_br(p.validade_ate) if isinstance(p.validade_ate, str) and p.validade_ate else '—'}"
                      + (f" | recado: {p.recado}" if isinstance(p.recado, str) and p.recado else ""))
    linhas.append("\nDOCUMENTOS PUBLICADOS:")
    for d in c["docs"].head(40).itertuples():
        linhas.append(f"- {d.nome} | {d.tipo} | {_br(d.enviado_em)}")
    linhas.append("\nPRÓXIMAS VISITAS:")
    for v in (c["visitas"].itertuples() if c["visitas"] is not None else []):
        linhas.append(f"- {v.tipo} em {_br(v.data)} {v.hora_ini or ''}")
    linhas.append("\nPEDIDOS DO CLIENTE:")
    for s in (c["sol"].head(10).itertuples() if c["sol"] is not None else []):
        linhas.append(f"- {s.tipo} de {_br(s.criado_em)}: {s.status}" + (f" | resposta: {s.resposta}" if s.resposta else ""))
    try:
        import comunicados
        linhas.append("\nPERGUNTAS FREQUENTES (use para dúvidas gerais):")
        for p, r in comunicados.faq():
            linhas.append(f"- {p} → {r}")
    except Exception:  # noqa: BLE001
        pass
    return "\n".join(linhas)


def ia_ligada() -> bool:
    return bool(banco._segredo("ANTHROPIC_API_KEY"))


def resposta_ia(pergunta: str, historico: list[dict], c: dict) -> str:
    sistema = (
        "Você é o assistente do Portal do Cliente da Superposição Engenharia (SPDA, aterramento, laudos elétricos). "
        "Responda em português do Brasil, de forma curta e cordial, usando SOMENTE os dados do cliente abaixo. "
        "Se a informação não estiver nos dados, diga que não encontrou e sugira enviar a pergunta para a equipe. "
        "Não invente datas, valores, prazos ou conclusões técnicas; não dê parecer técnico ou jurídico; não fale de "
        "preços. Indique o botão do portal quando ajudar (📄 Documentos, 📅 Vencimentos, ✉️ Solicitar serviço, "
        "🗂️ Minhas solicitações).\n\nDADOS DO CLIENTE:\n" + _texto_dados(c))
    msgs = [{"role": m["role"], "content": m["content"]} for m in historico[-8:]]
    msgs.append({"role": "user", "content": pergunta})
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=60,
                      headers={"x-api-key": banco._segredo("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01",
                               "content-type": "application/json"},
                      json={"model": banco._segredo("ASSISTENTE_MODELO") or MODELO_PADRAO, "max_tokens": 600,
                            "system": sistema, "messages": msgs})
    r.raise_for_status()
    return "".join(b.get("text", "") for b in r.json().get("content", [])).strip() or NAO_SEI


def _faq_resposta(pergunta: str) -> str | None:
    try:
        import comunicados
        return comunicados.melhor_resposta(pergunta)
    except Exception:  # noqa: BLE001
        return None


def responder(pergunta: str, historico: list[dict], c: dict) -> str:
    pronta = resposta_pronta(pergunta, c) or _faq_resposta(pergunta)
    if ia_ligada():
        try:
            return resposta_ia(pergunta, historico, c)
        except Exception:  # noqa: BLE001 — IA fora do ar: cai para as respostas prontas
            return pronta or NAO_SEI
    return pronta or NAO_SEI
