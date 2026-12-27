"""
drive_docs.py — Documentos do Portal do Cliente vindos do Google Drive.

Como funciona
-------------
* No Drive, cada cliente tem sua pasta dentro de "1- CLIENTES" (ex.: "77- CONDOMINIO NATURE...").
* Dentro dela, a subpasta "PORTAL DO CLIENTE" guarda o que o cliente pode ver, separado em
  LAUDOS, ART, PROJETOS e RELATÓRIOS (o tipo do documento vem do nome da subpasta).
* O sistema lê essas pastas com uma conta de serviço do Google, SOMENTE LEITURA, e guarda aqui
  apenas a lista dos arquivos. O arquivo em si fica no Drive e é baixado na hora em que o
  cliente clica em "Baixar" — nada é tornado público no Drive.
* Arquivo colocado na pasta aparece no portal sozinho; arquivo apagado ou movido para fora some.

Secrets necessários (nos dois apps)
-----------------------------------
GOOGLE_CONTA_SERVICO  = '''{ ...conteúdo do arquivo .json da conta de serviço... }'''
DRIVE_PASTA_CLIENTES  = "ID da pasta 1- CLIENTES"
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

import pandas as pd
import requests

import banco

API = "https://www.googleapis.com/drive/v3"
ESCOPO = ["https://www.googleapis.com/auth/drive.readonly"]
PASTA = "application/vnd.google-apps.folder"
NOME_PASTA_PORTAL = "PORTAL DO CLIENTE"

# subpasta -> tipo mostrado no portal
TIPOS_PASTA = {
    "LAUDO": "Laudo", "LAUDOS": "Laudo",
    "ART": "ART", "ARTS": "ART",
    "PROJETO": "Projeto", "PROJETOS": "Projeto",
    "RELATORIO": "Relatório", "RELATORIOS": "Relatório",
    "FOTO": "Fotos", "FOTOS": "Fotos",
    "CERTIFICADO": "Certificado", "CERTIFICADOS": "Certificado",
}
# arquivos do Google (Docs, Planilhas...) são baixados convertidos
EXPORTAR = {
    "application/vnd.google-apps.document": ("application/pdf", ".pdf"),
    "application/vnd.google-apps.spreadsheet":
        ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
    "application/vnd.google-apps.presentation": ("application/pdf", ".pdf"),
    "application/vnd.google-apps.drawing": ("application/pdf", ".pdf"),
}
INTERVALO_GERAL = 15 * 60     # sistema interno: busca tudo no máximo a cada 15 min
INTERVALO_CLIENTE = 3 * 60    # portal: busca a pasta do cliente no máximo a cada 3 min

SCHEMA = """
CREATE TABLE IF NOT EXISTS drive_pastas (
    pasta_id      TEXT PRIMARY KEY,
    nome          TEXT,
    portal_id     TEXT,
    cliente       TEXT,
    manual        INTEGER DEFAULT 0,
    atualizado_em TEXT
);
CREATE TABLE IF NOT EXISTS drive_arquivos (
    drive_id      TEXT PRIMARY KEY,
    pasta_id      TEXT,
    cliente       TEXT,
    tipo          TEXT,
    nome          TEXT,
    arquivo_nome  TEXT,
    mime          TEXT,
    tamanho       INTEGER,
    modificado_em TEXT,
    visivel       INTEGER DEFAULT 1,
    ativo         INTEGER DEFAULT 1,
    encontrado_em TEXT,
    visto_em      TEXT
);
CREATE TABLE IF NOT EXISTS drive_estado (
    chave TEXT PRIMARY KEY,
    valor TEXT
);
"""


# =============================================================================
# CONFIGURAÇÃO E ACESSO AO GOOGLE
# =============================================================================
def _credenciais_info() -> dict | None:
    bruto = banco._segredo("GOOGLE_CONTA_SERVICO")
    if not bruto:
        return None
    if isinstance(bruto, dict) or hasattr(bruto, "keys"):
        return dict(bruto)
    try:
        return json.loads(str(bruto))
    except ValueError:
        return None


def pasta_raiz() -> str | None:
    v = banco._segredo("DRIVE_PASTA_CLIENTES")
    return str(v).strip() if v else None


def configurado() -> bool:
    return bool(_credenciais_info() and pasta_raiz())


def email_conta() -> str | None:
    info = _credenciais_info()
    return info.get("client_email") if info else None


_token = {"valor": None, "expira": 0.0}


def _cabecalho() -> dict:
    if not _token["valor"] or time.time() > _token["expira"] - 120:
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request
        cred = service_account.Credentials.from_service_account_info(_credenciais_info(), scopes=ESCOPO)
        cred.refresh(Request())
        _token["valor"] = cred.token
        _token["expira"] = cred.expiry.timestamp() if cred.expiry else time.time() + 3000
    return {"Authorization": f"Bearer {_token['valor']}"}


def _get(caminho: str, params: dict | None = None, stream: bool = False) -> requests.Response:
    for tentativa in range(3):
        r = requests.get(f"{API}/{caminho}", headers=_cabecalho(), params=params, timeout=60, stream=stream)
        if r.status_code == 401 and tentativa == 0:
            _token["valor"] = None
            continue
        if r.status_code in (429, 500, 502, 503) and tentativa < 2:
            time.sleep(2 * (tentativa + 1))
            continue
        r.raise_for_status()
        return r
    r.raise_for_status()
    return r


def _listar(q: str, campos: str = "id,name,mimeType,size,modifiedTime,parents") -> list[dict]:
    itens, pagina = [], None
    while True:
        params = {"q": q, "fields": f"nextPageToken,files({campos})", "pageSize": 1000,
                  "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if pagina:
            params["pageToken"] = pagina
        dados = _get("files", params).json()
        itens += dados.get("files", [])
        pagina = dados.get("nextPageToken")
        if not pagina:
            return itens


def testar() -> tuple[bool, str]:
    if not _credenciais_info():
        return False, "Falta GOOGLE_CONTA_SERVICO nos Secrets."
    if not pasta_raiz():
        return False, "Falta DRIVE_PASTA_CLIENTES nos Secrets."
    try:
        r = _get(f"files/{pasta_raiz()}", {"fields": "id,name", "supportsAllDrives": "true"}).json()
        return True, f"Conectado à pasta “{r.get('name')}”."
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code == 404:
            return False, (f"A conta {email_conta()} ainda não enxerga a pasta. Compartilhe a pasta "
                           "“1- CLIENTES” com esse e-mail como Leitor.")
        return False, f"Erro do Google: {e}"
    except Exception as e:  # noqa: BLE001
        return False, f"Não foi possível conectar: {e}"


# =============================================================================
# BANCO
# =============================================================================
def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _estado(chave: str) -> str | None:
    with banco.conectar() as con:
        r = con.execute("SELECT valor FROM drive_estado WHERE chave = ?", (chave,)).fetchone()
    return r[0] if r else None


def _marcar(chave: str, valor: str) -> None:
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO drive_estado (chave, valor) VALUES (?, ?)", (chave, valor))


def _ler(sql: str, params: tuple = ()) -> pd.DataFrame:
    with banco.conectar() as con:
        return pd.read_sql_query(sql, con, params=params)


# =============================================================================
# LIGAR PASTA DO DRIVE <-> CLIENTE DO SISTEMA
# =============================================================================
_IGNORAR = {"CONDOMINIO", "EDIFICIO", "RESIDENCIAL", "DE", "DA", "DO", "DAS", "DOS", "E",
            "LTDA", "SA", "ME", "EIRELI", "CENTRO", "EMPRESARIAL"}


def _sem_acento(txt: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", txt or "") if unicodedata.category(c) != "Mn")


def _numero(txt: str) -> str | None:
    m = re.match(r"\s*(\d{1,4})\s*-", txt or "")
    if not m:
        return None
    return m.group(1).lstrip("0") or "0"


def _palavras(txt: str) -> list[str]:
    txt = re.sub(r"^\s*\d{1,4}\s*-\s*", "", _sem_acento(txt).upper())
    return [p for p in re.findall(r"[A-Z0-9]+", txt) if p not in _IGNORAR]


def _parecido(a: str, b: str) -> bool:
    if a == b:
        return True
    if len(a) < 4 or len(b) < 4 or a.isdigit() or b.isdigit():
        return False
    return SequenceMatcher(None, a, b).ratio() >= 0.8


def pontuar(nome_pasta: str, cliente: str) -> float:
    """0 a 1: quanto o nome da pasta do Drive combina com o nome do cliente no sistema."""
    n1, n2 = _numero(nome_pasta), _numero(cliente)
    if n1 and n2:
        return 1.0 if n1 == n2 else 0.0
    a, b = _palavras(nome_pasta), _palavras(cliente)
    if not a or not b:
        return 0.0
    curto, longo = (a, b) if len(a) <= len(b) else (b, a)
    if len(curto) == 1 and len(curto[0]) < 3:
        return 0.0
    acertos = sum(1 for p in curto if any(_parecido(p, q) for q in longo))
    return acertos / len(curto)


def sugerir_cliente(nome_pasta: str, clientes: list[str]) -> str | None:
    melhores = sorted(((pontuar(nome_pasta, c), c) for c in clientes), reverse=True)
    if not melhores or melhores[0][0] < 1.0:
        return None
    if len(melhores) > 1 and melhores[1][0] >= 1.0:
        return None  # empate: deixa para ligar à mão
    return melhores[0][1]


def _clientes_sistema() -> list[str]:
    with banco.conectar() as con:
        rows = con.execute("SELECT DISTINCT cliente FROM projetos WHERE cliente IS NOT NULL AND cliente != ''").fetchall()
    return sorted(r[0] for r in rows)


def _chave_portal(nome: str) -> bool:
    return _sem_acento(nome).strip().upper() == NOME_PASTA_PORTAL


def sincronizar_pastas() -> int:
    """Acha as pastas 'PORTAL DO CLIENTE' e liga cada uma a um cliente do sistema. Retorna quantas há."""
    preparar()
    raiz = pasta_raiz()
    pastas_cliente = {f["id"]: f["name"] for f in
                      _listar(f"'{raiz}' in parents and mimeType = '{PASTA}' and trashed = false", "id,name")}
    portais = [f for f in _listar(f"name = '{NOME_PASTA_PORTAL}' and mimeType = '{PASTA}' and trashed = false",
                                  "id,name,parents")
               if any(p in pastas_cliente for p in f.get("parents", []))]
    clientes = _clientes_sistema()
    atuais = _ler("SELECT pasta_id, cliente, manual FROM drive_pastas").set_index("pasta_id")
    vistos = set()
    with banco.conectar() as con:
        for f in portais:
            pai = next(p for p in f["parents"] if p in pastas_cliente)
            vistos.add(pai)
            nome = pastas_cliente[pai]
            anterior = atuais.at[pai, "cliente"] if pai in atuais.index else None
            anterior = anterior if isinstance(anterior, str) and anterior else None
            manual = int(atuais.at[pai, "manual"] or 0) if pai in atuais.index else 0
            if manual:
                cliente = anterior                      # ligação feita à mão: respeita
            elif anterior and anterior in clientes:
                cliente = anterior
            else:                                       # nova, ou cliente renomeado: sugere de novo
                cliente = sugerir_cliente(nome, clientes)
            con.execute("INSERT OR REPLACE INTO drive_pastas (pasta_id, nome, portal_id, cliente, manual, "
                        "atualizado_em) VALUES (?, ?, ?, ?, ?, ?)",
                        (pai, nome, f["id"], cliente if isinstance(cliente, str) else None, manual, _agora()))
        for pasta_id in atuais.index:
            if pasta_id not in vistos:   # pasta PORTAL apagada no Drive
                con.execute("DELETE FROM drive_pastas WHERE pasta_id = ?", (pasta_id,))
                con.execute("UPDATE drive_arquivos SET ativo = 0 WHERE pasta_id = ?", (pasta_id,))
    _marcar("pastas_em", str(time.time()))
    return len(portais)


def ligar_pasta(pasta_id: str, cliente: str | None) -> None:
    with banco.conectar() as con:
        con.execute("UPDATE drive_pastas SET cliente = ?, manual = 1, atualizado_em = ? WHERE pasta_id = ?",
                    (cliente or None, _agora(), pasta_id))
        con.execute("UPDATE drive_arquivos SET cliente = ? WHERE pasta_id = ?", (cliente or None, pasta_id))


def pastas() -> pd.DataFrame:
    preparar()
    return _ler("SELECT p.pasta_id, p.nome, p.portal_id, p.cliente, p.manual, "
                "(SELECT COUNT(*) FROM drive_arquivos a WHERE a.pasta_id = p.pasta_id AND a.ativo = 1) AS arquivos "
                "FROM drive_pastas p ORDER BY p.nome")


# =============================================================================
# ARQUIVOS
# =============================================================================
def _tipo_por_nome(nome: str) -> str:
    n = _sem_acento(nome).upper()
    for chave, tipo in (("LAUDO", "Laudo"), ("ART", "ART"), ("RELATORIO", "Relatório"),
                        ("PROJETO", "Projeto"), ("CERTIFICADO", "Certificado"), ("FOTO", "Fotos")):
        if re.search(rf"\b{chave}", n):
            return tipo
    return "Outro"


def _arquivos_das_pastas(portais: list[tuple[str, str]]) -> dict[str, list[tuple[dict, str]]]:
    """Arquivos dentro de cada pasta PORTAL (e subpastas, até 3 níveis), com o tipo de cada um.
    Lê várias pastas por consulta, para gastar poucas chamadas ao Google."""
    resultado: dict[str, list[tuple[dict, str]]] = {pasta_id: [] for pasta_id, _ in portais}
    nivel_atual = {portal_id: (pasta_id, None) for pasta_id, portal_id in portais}
    for nivel in range(4):
        if not nivel_atual:
            break
        proximo = {}
        ids = list(nivel_atual)
        for i in range(0, len(ids), 30):
            lote = ids[i:i + 30]
            q = "(" + " or ".join(f"'{x}' in parents" for x in lote) + ") and trashed = false"
            for f in _listar(q):
                pai = next((x for x in f.get("parents", []) if x in nivel_atual), None)
                if pai is None:
                    continue
                pasta_id, tipo_pai = nivel_atual[pai]
                if f["mimeType"] == PASTA:
                    if nivel < 3:
                        chave = _sem_acento(f["name"]).strip().upper()
                        proximo[f["id"]] = (pasta_id, TIPOS_PASTA.get(chave, tipo_pai or "Outro"))
                elif not f["mimeType"].startswith("application/vnd.google-apps.") or f["mimeType"] in EXPORTAR:
                    resultado[pasta_id].append((f, tipo_pai or _tipo_por_nome(f["name"])))
        nivel_atual = proximo
    return resultado


def sincronizar_pasta(pasta_id: str, cliente: str | None, encontrados: list[tuple[dict, str]]) -> int:
    agora = _agora()
    recentes = []   # arquivos novos modificados há pouco → notificação no celular
    limite = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    with banco.conectar() as con:
        ids = []
        for f, tipo in encontrados:
            ids.append(f["id"])
            nome_arq = f["name"]
            mime = f["mimeType"]
            if mime in EXPORTAR and not nome_arq.lower().endswith(EXPORTAR[mime][1]):
                nome_arq += EXPORTAR[mime][1]
            existe = con.execute("SELECT 1 FROM drive_arquivos WHERE drive_id = ?", (f["id"],)).fetchone()
            if existe:
                con.execute("UPDATE drive_arquivos SET pasta_id = ?, cliente = ?, tipo = ?, nome = ?, arquivo_nome = ?, "
                            "mime = ?, tamanho = ?, modificado_em = ?, ativo = 1, visto_em = ? WHERE drive_id = ?",
                            (pasta_id, cliente, tipo, _nome_bonito(f["name"]), nome_arq, mime,
                             int(f.get("size") or 0), f.get("modifiedTime"), agora, f["id"]))
            else:
                con.execute("INSERT INTO drive_arquivos (drive_id, pasta_id, cliente, tipo, nome, arquivo_nome, mime, "
                            "tamanho, modificado_em, visivel, ativo, encontrado_em, visto_em) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?)",
                            (f["id"], pasta_id, cliente, tipo, _nome_bonito(f["name"]), nome_arq, mime,
                             int(f.get("size") or 0), f.get("modifiedTime"), agora, agora))
                if (f.get("modifiedTime") or "") >= limite:
                    recentes.append(_nome_bonito(f["name"]))
        # o que saiu da pasta deixa de aparecer
        marcas = ",".join("?" * len(ids)) or "''"
        con.execute(f"UPDATE drive_arquivos SET ativo = 0 WHERE pasta_id = ? AND drive_id NOT IN ({marcas})",
                    (pasta_id, *ids))
    if recentes and cliente:
        try:
            import notificacoes
            if len(recentes) == 1:
                notificacoes.avisar(cliente, "📄 Documento novo no portal", recentes[0])
            else:
                notificacoes.avisar(cliente, f"📄 {len(recentes)} documentos novos no portal", ", ".join(recentes[:3]))
        except Exception:  # noqa: BLE001
            pass
    return len(encontrados)


def _nome_bonito(nome: str) -> str:
    return re.sub(r"\.[A-Za-z0-9]{2,5}$", "", nome).strip()


def sincronizar_tudo(forcar: bool = False) -> dict:
    """Atualiza pastas e arquivos de todos os clientes. Sem `forcar`, respeita o intervalo de 15 min."""
    if not configurado():
        return {"ok": False, "motivo": "não configurado"}
    preparar()
    ultimo = float(_estado("tudo_em") or 0)
    if not forcar and time.time() - ultimo < INTERVALO_GERAL:
        return {"ok": True, "pulado": True}
    n_pastas = sincronizar_pastas()
    lista = pastas()
    achados = _arquivos_das_pastas([(p.pasta_id, p.portal_id) for p in lista.itertuples()])
    n_arq = 0
    for p in lista.itertuples():
        n_arq += sincronizar_pasta(p.pasta_id, p.cliente if isinstance(p.cliente, str) else None,
                                   achados.get(p.pasta_id, []))
    _marcar("tudo_em", str(time.time()))
    banco.limpar_memoria()
    return {"ok": True, "pastas": n_pastas, "arquivos": n_arq}


def sincronizar_cliente(cliente: str) -> None:
    """Usado no portal: atualiza só as pastas daquele cliente (no máximo a cada 3 min)."""
    if not configurado():
        return
    preparar()
    chave = f"cli:{cliente}"
    if time.time() - float(_estado(chave) or 0) < INTERVALO_CLIENTE:
        return
    minhas = _ler("SELECT pasta_id, portal_id FROM drive_pastas WHERE cliente = ?", (cliente,))
    if minhas.empty and time.time() - float(_estado("pastas_em") or 0) > INTERVALO_CLIENTE:
        sincronizar_pastas()    # pasta nova no Drive: procura de novo
        minhas = _ler("SELECT pasta_id, portal_id FROM drive_pastas WHERE cliente = ?", (cliente,))
    achados = _arquivos_das_pastas([(p.pasta_id, p.portal_id) for p in minhas.itertuples()])
    for p in minhas.itertuples():
        sincronizar_pasta(p.pasta_id, cliente, achados.get(p.pasta_id, []))
    _marcar(chave, str(time.time()))
    banco.limpar_memoria()


def ultima_busca() -> str | None:
    v = _estado("tudo_em")
    return datetime.fromtimestamp(float(v)).strftime("%d/%m/%Y %H:%M") if v else None


def arquivos(cliente: str | None = None, so_visiveis: bool = False) -> pd.DataFrame:
    preparar()
    sql = ("SELECT drive_id, pasta_id, cliente, tipo, nome, arquivo_nome, mime, tamanho, modificado_em, visivel "
           "FROM drive_arquivos WHERE ativo = 1")
    params: tuple = ()
    if cliente is not None:
        sql += " AND cliente = ?"
        params = (cliente,)
    if so_visiveis:
        sql += " AND visivel = 1"
    return _ler(sql + " ORDER BY modificado_em DESC", params)


def mudar_visibilidade(drive_id: str, visivel: bool) -> None:
    with banco.conectar() as con:
        con.execute("UPDATE drive_arquivos SET visivel = ? WHERE drive_id = ?", (1 if visivel else 0, drive_id))


def baixar(drive_id: str, cliente: str | None = None) -> bytes:
    """Baixa o arquivo do Drive. Com `cliente`, só entrega se o arquivo for daquele cliente e estiver liberado."""
    with banco.conectar() as con:
        r = con.execute("SELECT cliente, mime, visivel, ativo FROM drive_arquivos WHERE drive_id = ?",
                        (drive_id,)).fetchone()
    if not r:
        return b""
    dono, mime, visivel, ativo = r
    if cliente is not None and (dono != cliente or not visivel or not ativo):
        return b""
    if mime in EXPORTAR:
        return _get(f"files/{drive_id}/export", {"mimeType": EXPORTAR[mime][0]}).content
    return _get(f"files/{drive_id}", {"alt": "media", "supportsAllDrives": "true"}).content


def mime_download(mime: str) -> str:
    return EXPORTAR[mime][0] if mime in EXPORTAR else (mime or "application/octet-stream")
