"""
lgpd.py — Privacidade no Portal do Cliente (Lei 13.709/2018 — LGPD).

* No primeiro acesso (e sempre que o aviso mudar de versão), o cliente lê o Aviso de Privacidade
  e os Termos de Uso e precisa aceitar para entrar. O aceite fica registrado (e-mail, versão,
  data/hora e navegador).
* No rodapé do portal: o aviso completo, a opção de não receber e-mails opcionais (pedidos de
  avaliação) e o botão para exercer os direitos do titular (acesso, correção, exclusão...).

O texto é um modelo inicial: revise com o seu contador/advogado e ajuste em AVISO / TERMOS.
Ao mudar o texto, troque VERSAO para pedir novo aceite a todos.
"""
from __future__ import annotations

from datetime import datetime

import banco

VERSAO = "2026-12"

SCHEMA = """
CREATE TABLE IF NOT EXISTS lgpd_aceites (
    email      TEXT NOT NULL,
    versao     TEXT NOT NULL,
    aceito_em  TEXT,
    navegador  TEXT,
    PRIMARY KEY (email, versao)
);
CREATE TABLE IF NOT EXISTS lgpd_preferencias (
    email          TEXT PRIMARY KEY,
    sem_opcionais  INTEGER DEFAULT 0,
    atualizado_em  TEXT
);
"""

AVISO = """
**Quem somos.** Superposição Engenharia LTDA{cnpj} é a controladora dos dados tratados neste portal.
Contato do encarregado de dados: **{contato}**.

**Quais dados usamos.** Seu e-mail e nome de contato; a empresa ou condomínio a que você está vinculado;
os registros de acesso ao portal (data e hora de envio e uso do código); os pedidos, mensagens e arquivos
que você envia; e os documentos técnicos dos serviços (laudos, ARTs, relatórios, fotos das instalações).

**Para quê.** Para liberar o seu acesso com segurança, prestar e acompanhar os serviços contratados,
disponibilizar documentos, avisar sobre vencimentos e renovações, responder seus pedidos e,
se você não se opuser, pedir sua avaliação sobre o atendimento.

**Com base em quê.** Execução do contrato de prestação de serviços e procedimentos preliminares a ele;
cumprimento de obrigações legais e regulatórias (por exemplo, guarda de documentos técnicos e ARTs);
e legítimo interesse, para comunicações sobre os seus serviços e pedidos de avaliação — dos quais você
pode sair a qualquer momento.

**Com quem compartilhamos.** Apenas com fornecedores que operam o portal por nossa conta: hospedagem
do aplicativo e do banco de dados (Streamlit e Turso, com servidores fora do Brasil), armazenamento
de arquivos (Google Drive), envio de e-mails (provedor de e-mail da empresa) e aviso à equipe de chamados
urgentes (serviço de notificações; vai só o nome do cliente e o tipo do problema). Não vendemos dados.
Documentos podem ser apresentados a autoridades quando a lei exigir.

**Por quanto tempo.** Pelo tempo da relação com a sua empresa e, depois, pelo prazo necessário para
cumprir obrigações legais e a guarda de documentos técnicos. O acesso ao portal é encerrado quando
o vínculo termina ou a seu pedido.

**Segurança.** Acesso por código de uso único enviado ao seu e-mail, conexão criptografada e
cada cliente vê somente os próprios dados. Se você marcar "lembrar este aparelho", guardamos no seu navegador
um identificador aleatório que vale por até 30 dias (no nosso banco fica só um resumo dele); "Sair" apaga.

**Seus direitos.** Você pode pedir confirmação e acesso aos dados, correção, anonimização, bloqueio ou
eliminação de dados desnecessários, portabilidade, informação sobre compartilhamentos e oposição a
comunicações opcionais — pelo botão abaixo ou pelo e-mail {contato}. Você também pode reclamar à
Autoridade Nacional de Proteção de Dados (ANPD).
"""

TERMOS = """
**Termos de uso do portal.** O acesso é pessoal e intransferível, vinculado ao e-mail liberado pela
Superposição Engenharia. Os documentos disponibilizados são de uso da empresa/condomínio cliente e
não devem ser alterados. Os arquivos enviados por você devem ser relacionados aos serviços e não conter
dados pessoais sensíveis desnecessários. O acesso pode ser suspenso em caso de uso indevido ou fim
do vínculo.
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


def textos() -> tuple[str, str]:
    cnpj = _config("insp_cnpj")
    contato = _config("lgpd_contato") or _config("insp_contato") or "contato@superposicaoengenharia.com.br"
    return AVISO.format(cnpj=f" (CNPJ {cnpj})" if cnpj else "", contato=contato), TERMOS


def aceitou(email: str) -> bool:
    preparar()
    with banco.conectar() as con:
        return con.execute("SELECT 1 FROM lgpd_aceites WHERE email = ? AND versao = ?",
                           (email, VERSAO)).fetchone() is not None


def registrar_aceite(email: str, navegador: str = "") -> None:
    preparar()
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO lgpd_aceites (email, versao, aceito_em, navegador) VALUES (?, ?, ?, ?)",
                    (email, VERSAO, datetime.now().isoformat(timespec="seconds"), (navegador or "")[:250]))


def aceites() -> dict[str, str]:
    """e-mail -> data do aceite da versão atual (para a tela de acessos do sistema)."""
    try:
        preparar()
        with banco.conectar() as con:
            return {r[0]: r[1] for r in con.execute("SELECT email, aceito_em FROM lgpd_aceites WHERE versao = ?",
                                                    (VERSAO,)).fetchall()}
    except Exception:  # noqa: BLE001
        return {}


def sem_opcionais(email: str) -> bool:
    try:
        preparar()
        with banco.conectar() as con:
            r = con.execute("SELECT sem_opcionais FROM lgpd_preferencias WHERE email = ?", (email,)).fetchone()
        return bool(r and r[0])
    except Exception:  # noqa: BLE001
        return False


def definir_opcionais(email: str, recusar: bool) -> None:
    preparar()
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO lgpd_preferencias (email, sem_opcionais, atualizado_em) VALUES (?, ?, ?)",
                    (email, 1 if recusar else 0, datetime.now().isoformat(timespec="seconds")))
