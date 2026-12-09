#!/usr/bin/env python3
"""Painel OB-UDPST: interface web local para rodar e visualizar testes do udpst.

Uso:
    python3 painel/painel.py [--porta 8091] [--host 127.0.0.1] [--udpst ./udpst]

Depois abra http://localhost:8091 no navegador.
Só usa a biblioteca padrão do Python (nenhuma instalação necessária).
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

AQUI = Path(__file__).resolve().parent
PASTA_RESULTADOS = AQUI / "resultados"

# Endereço do servidor: hostname, IPv4 ou [IPv6], com porta opcional
RE_SERVIDOR = re.compile(r"^(\[[0-9a-fA-F:.]+\]|[A-Za-z0-9.\-]+)(:\d{1,5})?$")

RE_SUB = re.compile(
    r"Sub-Interval\[(\d+)\]\(sec\):\s*([\d.]+), Delivered\(%\):\s*([\d.]+), "
    r"Loss/OoO/Dup: (\d+)/(\d+)/(\d+), OWDVar\(ms\): (\d+)/(\d+)/(\d+), "
    r"RTTVar\(ms\): (\d+)/(\d+)/(\d+), Mbps\(L3/IP\):\s*([\d.]+)")
RE_RESUMO = re.compile(
    r"(Upstream|Downstream) Summary Delivered\(%\):\s*([\d.]+), Loss/OoO/Dup: (\d+)/(\d+)/(\d+), "
    r"OWDVar\(ms\): (\d+)/(\d+)/(\d+), RTTVar\(ms\): (\d+)/(\d+)/(\d+), Mbps\(L3/IP\):\s*([\d.]+)")
RE_MINIMO = re.compile(
    r"(?:Upstream|Downstream) Minimum One-Way Delay\(ms\): (-?\d+).*Round-Trip Time\(ms\): (\d+), "
    r"Active Connections: (\d+)")
RE_MAXIMO = re.compile(
    r"(?:Upstream|Downstream) Maximum Mbps\(L3/IP\):\s*([\d.]+), Mbps\(L2/Eth\):\s*([\d.]+), "
    r"Mbps\(L1/Eth\):\s*([\d.]+)")

estado_lock = threading.Lock()
teste_atual = None  # dict do teste em execução
UDPST = None


def salvar(teste):
    PASTA_RESULTADOS.mkdir(exist_ok=True)
    (PASTA_RESULTADOS / f"{teste['id']}.json").write_text(json.dumps(teste, indent=1))


def carregar_todos():
    if not PASTA_RESULTADOS.exists():
        return []
    testes = []
    for f in PASTA_RESULTADOS.glob("*.json"):
        try:
            testes.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            pass
    testes.sort(key=lambda t: t.get("inicio", ""), reverse=True)
    return testes


def interpretar_linha(teste, linha):
    m = RE_SUB.search(linha)
    if m:
        g = m.groups()
        teste["intervalos"].append({
            "n": int(g[0]), "seg": float(g[1]), "entregue": float(g[2]),
            "perda": int(g[3]), "fora_ordem": int(g[4]), "dup": int(g[5]),
            "owd_min": int(g[6]), "owd_med": int(g[7]), "owd_max": int(g[8]),
            "rtt_min": int(g[9]), "rtt_med": int(g[10]), "rtt_max": int(g[11]),
            "mbps": float(g[12]),
        })
        return
    m = RE_RESUMO.search(linha)
    if m:
        g = m.groups()
        teste["resumo"].update({
            "entregue": float(g[1]), "perda": int(g[2]), "fora_ordem": int(g[3]), "dup": int(g[4]),
            "owd_max": int(g[7]), "rtt_max": int(g[10]), "mbps_media": float(g[11]),
        })
        return
    m = RE_MINIMO.search(linha)
    if m:
        teste["resumo"].update({"owd_min": int(m.group(1)), "rtt_min": int(m.group(2)),
                                "conexoes": int(m.group(3))})
        return
    m = RE_MAXIMO.search(linha)
    if m:
        teste["resumo"].update({"mbps_max": float(m.group(1)), "mbps_l2": float(m.group(2)),
                                "mbps_l1": float(m.group(3))})
        return
    if "ERROR" in linha or "WARNING" in linha:
        teste["avisos"].append(linha.strip())


# Tabela de taxas do udpst (a mesma de `udpst -S`), lida do próprio binário na
# inicialização. Resumo: índice 0 = ~0,11 Mbps; 1-999 = 1 a 999 Mbps; de 1000 em
# diante passos maiores (até dezenas de Gbps). Acima do índice 1063 a tabela muda
# quando se usa -j, por isso guardamos as duas versões.
TABELAS = {}               # {sem_jumbo (bool): [Mbps do índice 0, 1, 2, ...]}
BANDA_MAX_CLIENTE = 32767  # limite do udpst para -B no cliente (INT16_MAX)
RE_TABELA = re.compile(r"^\s*(\d+)\)\s.*?([\d.]+)\s*$")


def carregar_tabelas():
    for sem_jumbo in (False, True):
        cmd = [UDPST, "-S"] + (["-j"] if sem_jumbo else [])
        saida = subprocess.run(cmd, capture_output=True, text=True).stdout
        taxas = {}
        for linha in saida.splitlines():
            m = RE_TABELA.match(linha)
            if m:
                taxas[int(m.group(1))] = float(m.group(2))
        if not taxas or 0 not in taxas:
            raise SystemExit(f"Não consegui ler a tabela de taxas com: {' '.join(cmd)}")
        TABELAS[sem_jumbo] = [taxas[i] for i in range(max(taxas) + 1)]


def mbps_para_indice(mbps, sem_jumbo=True):
    """Índice da tabela cuja taxa é a mais próxima do valor pedido."""
    tabela = TABELAS[sem_jumbo]
    return min(range(len(tabela)), key=lambda i: (abs(tabela[i] - mbps), i))


def indice_para_mbps(indice, sem_jumbo=True):
    return TABELAS[sem_jumbo][indice]


def ler_mbps(dados, campo, nome, minimo, maximo):
    """Lê um campo opcional em Mbps. Retorna (valor ou None, mensagem de erro ou None)."""
    bruto = dados.get(campo)
    if bruto is None or str(bruto).strip() == "":
        return None, None
    try:
        valor = float(str(bruto).replace(",", "."))
    except ValueError:
        return None, f"{nome}: informe um número em Mbps."
    if not minimo <= valor <= maximo:
        return None, f"{nome}: deve estar entre {minimo:g} e {maximo:g} Mbps."
    return valor, None


# Cenário de simulação: switches com um valor de interferência. São só metadados
# para o relatório: NÃO são passados ao udpst nem aplicados na rede.
MAX_SWITCHES = 32
RE_UNIDADE = re.compile(r"^[\w%/.\-µ° ]{0,12}$")


def validar_switches(lista):
    """Normaliza a lista de switches. Retorna (lista, mensagem de erro ou None)."""
    if lista is None or lista == "":
        return [], None
    if not isinstance(lista, list):
        return None, "Switches: formato inválido."
    if len(lista) > MAX_SWITCHES:
        return None, f"Switches: no máximo {MAX_SWITCHES}."
    saida = []
    for i, sw in enumerate(lista, 1):
        if not isinstance(sw, dict):
            return None, f"Switch {i}: formato inválido."
        nome = str(sw.get("nome") or "").strip()[:60] or f"Switch {i}"
        try:
            valor = float(str(sw.get("valor", "")).replace(",", "."))
        except ValueError:
            return None, f"{nome}: informe o valor da interferência (número)."
        if valor != valor or valor in (float("inf"), float("-inf")):
            return None, f"{nome}: valor inválido."
        unidade = str(sw.get("unidade") or "").strip()
        if not RE_UNIDADE.match(unidade):
            return None, f"{nome}: unidade inválida (até 12 caracteres)."
        saida.append({"nome": nome, "valor": valor, "unidade": unidade})
    return saida, None


def atualizar_switches(id_teste, lista):
    switches, erro = validar_switches(lista)
    if erro:
        return 400, {"erro": erro}
    arq = PASTA_RESULTADOS / f"{id_teste}.json"
    with estado_lock:
        if teste_atual is not None and teste_atual["id"] == id_teste:
            teste_atual["switches"] = switches   # ainda rodando: vale ao salvar
            return 200, {"switches": switches}
        if not arq.exists():
            return 404, {"erro": "Teste não encontrado."}
        teste = json.loads(arq.read_text())
        teste["switches"] = switches
        salvar(teste)
    return 200, {"switches": switches}


def executar(teste):
    global teste_atual
    cmd = [UDPST, "-d" if teste["sentido"] == "downstream" else "-u", "-t", str(teste["duracao"])]
    if teste["sem_jumbo"]:
        cmd.append("-j")
    taxa = teste.get("taxa") or {}
    if taxa.get("modo") == "fixa":
        cmd += ["-I", str(taxa["indice"])]
    elif taxa.get("modo") == "inicial":
        cmd += ["-I", "@" + str(taxa["indice"])]
    if teste.get("banda_max") is not None:
        cmd += ["-B", str(teste["banda_max"])]
    cmd.append(teste["servidor"])
    teste["comando"] = " ".join(["udpst"] + cmd[1:])
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1)
        for linha in proc.stdout:
            with estado_lock:
                teste["saida"].append(linha.rstrip("\n"))
                interpretar_linha(teste, linha)
        proc.wait()
        teste["codigo_saida"] = proc.returncode
    except OSError as e:
        teste["avisos"].append(f"Falha ao executar udpst: {e}")
        teste["codigo_saida"] = -1
    with estado_lock:
        ok = teste.get("codigo_saida") == 0 and "mbps_max" in teste["resumo"]
        teste["status"] = "concluido" if ok else "erro"
        teste["fim"] = datetime.now().isoformat(timespec="seconds")
        salvar(teste)
        teste_atual = None


def iniciar_teste(dados):
    global teste_atual
    servidor = str(dados.get("servidor", "")).strip()
    if not RE_SERVIDOR.match(servidor):
        return 400, {"erro": "Endereço de servidor inválido."}
    sentido = dados.get("sentido")
    if sentido not in ("downstream", "upstream"):
        return 400, {"erro": "Sentido deve ser downstream ou upstream."}
    try:
        duracao = int(dados.get("duracao", 10))
    except (TypeError, ValueError):
        duracao = 0
    if not 5 <= duracao <= 3600:
        return 400, {"erro": "Duração deve estar entre 5 e 3600 segundos."}

    # Opções de taxa: todas opcionais. Em branco = busca automática (comportamento padrão).
    sem_jumbo = bool(dados.get("sem_jumbo", True))
    limite = TABELAS[sem_jumbo][-1]
    fixa, erro = ler_mbps(dados, "taxa_fixa", "Taxa fixa", 0, limite)
    if erro:
        return 400, {"erro": erro}
    inicial, erro = ler_mbps(dados, "taxa_inicial", "Taxa inicial", 0, limite)
    if erro:
        return 400, {"erro": erro}
    banda, erro = ler_mbps(dados, "banda_max", "Banda máxima", 1, BANDA_MAX_CLIENTE)
    if erro:
        return 400, {"erro": erro}
    if fixa is not None and inicial is not None:
        return 400, {"erro": "Preencha só a taxa fixa OU a taxa inicial (as duas usam a opção -I)."}
    if fixa is not None:
        idx = mbps_para_indice(fixa, sem_jumbo)
        taxa = {"modo": "fixa", "mbps_pedido": fixa, "indice": idx,
                "mbps_efetivo": indice_para_mbps(idx, sem_jumbo)}
    elif inicial is not None:
        idx = mbps_para_indice(inicial, sem_jumbo)
        taxa = {"modo": "inicial", "mbps_pedido": inicial, "indice": idx,
                "mbps_efetivo": indice_para_mbps(idx, sem_jumbo)}
    else:
        taxa = {"modo": "auto"}
    switches, erro = validar_switches(dados.get("switches"))
    if erro:
        return 400, {"erro": erro}

    with estado_lock:
        if teste_atual is not None:
            return 409, {"erro": "Já existe um teste em andamento."}
        teste_atual = {
            "id": datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4],
            "servidor": servidor, "sentido": sentido, "duracao": duracao,
            "sem_jumbo": sem_jumbo,
            "taxa": taxa, "switches": switches, "banda_max": int(round(banda)) if banda is not None else None,
            "inicio": datetime.now().isoformat(timespec="seconds"),
            "status": "rodando", "intervalos": [], "resumo": {}, "avisos": [], "saida": [],
        }
        teste = teste_atual
    threading.Thread(target=executar, args=(teste,), daemon=True).start()
    return 200, {"id": teste["id"]}


def servidores_locais():
    """Processos udpst rodando como servidor nesta máquina."""
    try:
        out = subprocess.run(["pgrep", "-a", "udpst"], capture_output=True, text=True).stdout
    except OSError:
        return []
    lista = []
    for linha in out.splitlines():
        pid, _, cmd = linha.partition(" ")
        args = cmd.split()
        if not args or Path(args[0]).name != "udpst" or "-u" in args or "-d" in args:
            continue
        porta = args[args.index("-p") + 1] if "-p" in args and args.index("-p") + 1 < len(args) else "24601"
        lista.append({"pid": int(pid), "comando": cmd, "porta": porta, "sem_jumbo": "-j" in args})
    return lista


def ligar_servidor():
    if servidores_locais():
        return 409, {"erro": "Já existe um servidor udpst rodando."}
    log = open(AQUI / "servidor_udpst.log", "a")
    subprocess.Popen([UDPST, "-v", "-j"], stdout=log, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    time.sleep(0.5)
    return 200, {"servidores": servidores_locais()}


def desligar_servidor(pid):
    alvos = {s["pid"] for s in servidores_locais()}
    if pid not in alvos:
        return 404, {"erro": "Servidor não encontrado."}
    os.kill(pid, signal.SIGTERM)
    time.sleep(0.5)
    return 200, {"servidores": servidores_locais()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def responder(self, codigo, corpo, tipo="application/json; charset=utf-8"):
        dados = corpo if isinstance(corpo, bytes) else json.dumps(corpo).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(dados)

    ESTATICOS = {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/index.html": ("index.html", "text/html; charset=utf-8"),
        "/relatorio.html": ("relatorio.html", "text/html; charset=utf-8"),
        "/comum.js": ("comum.js", "text/javascript; charset=utf-8"),
    }

    def do_GET(self):
        self.path = urlsplit(self.path).path   # ignora ?query (ex.: relatorio.html?id=...)
        if self.path in self.ESTATICOS:
            nome, tipo = self.ESTATICOS[self.path]
            return self.responder(200, (AQUI / nome).read_bytes(), tipo)
        if self.path == "/api/estado":
            with estado_lock:
                atual = json.loads(json.dumps(teste_atual)) if teste_atual else None
            return self.responder(200, {"atual": atual, "servidores": servidores_locais(),
                                        "udpst": UDPST,
                                        "taxa_max": {"com_j": TABELAS[True][-1],
                                                     "sem_j": TABELAS[False][-1]},
                                        "banda_max": BANDA_MAX_CLIENTE})
        if self.path == "/api/testes":
            return self.responder(200, carregar_todos())
        m = re.fullmatch(r"/api/testes/([\w-]+)", self.path)
        if m:
            f = PASTA_RESULTADOS / f"{m.group(1)}.json"
            if f.exists():
                return self.responder(200, f.read_bytes())
        self.responder(404, {"erro": "Não encontrado."})

    def do_POST(self):
        tamanho = int(self.headers.get("Content-Length", 0) or 0)
        try:
            dados = json.loads(self.rfile.read(tamanho) or b"{}")
        except ValueError:
            return self.responder(400, {"erro": "JSON inválido."})
        if self.path == "/api/testes":
            return self.responder(*iniciar_teste(dados))
        m = re.fullmatch(r"/api/testes/([\w-]+)/switches", self.path)
        if m:
            return self.responder(*atualizar_switches(m.group(1), dados.get("switches")))
        if self.path == "/api/servidor/ligar":
            return self.responder(*ligar_servidor())
        if self.path == "/api/servidor/desligar":
            return self.responder(*desligar_servidor(int(dados.get("pid", 0))))
        self.responder(404, {"erro": "Não encontrado."})

    def do_DELETE(self):
        m = re.fullmatch(r"/api/testes/([\w-]+)", self.path)
        if m:
            f = PASTA_RESULTADOS / f"{m.group(1)}.json"
            if f.exists():
                f.unlink()
                return self.responder(200, {"ok": True})
        self.responder(404, {"erro": "Não encontrado."})


def achar_udpst(caminho):
    candidatos = [caminho] if caminho else [str(AQUI.parent / "udpst"), shutil.which("udpst")]
    for c in candidatos:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return os.path.abspath(c)
    raise SystemExit("Binário udpst não encontrado. Compile o projeto (cmake . && make) "
                     "ou informe o caminho com --udpst.")


def main():
    global UDPST
    ap = argparse.ArgumentParser(description="Painel web local para o OB-UDPST")
    ap.add_argument("--porta", type=int, default=8091)
    ap.add_argument("--host", default="127.0.0.1",
                    help="Interface de escuta (use 0.0.0.0 para acessar de outras máquinas)")
    ap.add_argument("--udpst", help="Caminho do binário udpst (padrão: ../udpst ou PATH)")
    args = ap.parse_args()
    UDPST = achar_udpst(args.udpst)
    carregar_tabelas()
    srv = ThreadingHTTPServer((args.host, args.porta), Handler)
    print(f"Painel OB-UDPST em http://{'localhost' if args.host in ('127.0.0.1', '0.0.0.0') else args.host}:{args.porta}")
    print(f"Usando udpst: {UDPST}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
