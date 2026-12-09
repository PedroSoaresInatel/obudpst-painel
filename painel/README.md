# Painel OB-UDPST

Interface web local para **rodar e visualizar testes de capacidade IP** com o
`udpst` (OB-UDPST, RFC 9097 / TR-471), sem precisar ler a saída do terminal.

O projeto OB-UDPST não tem interface gráfica: ele só gera saída em texto ou
JSON. Este painel é uma camada fina por cima do binário `udpst`. Ele monta o
comando, acompanha a execução ao vivo, interpreta os resultados e guarda um
histórico.

| Arquivo | O que é |
|---|---|
| `painel.py` | Servidor web (backend) e executor dos testes |
| `index.html` | Página principal do painel |
| `relatorio.html` | Página do relatório de um teste (para imprimir/salvar em PDF) |
| `comum.js` | JavaScript compartilhado pelas duas páginas (gráficos, formatação, switches) |
| `resultados/` | Um arquivo JSON por teste (criado automaticamente; fora do git) |

---

## Sumário

- [Requisitos](#requisitos)
- [Como rodar](#como-rodar)
- [Como usar](#como-usar)
- [Opções de taxa (opcionais)](#opções-de-taxa-opcionais)
- [Cenário de simulação (switches com interferência)](#cenário-de-simulação-switches-com-interferência)
- [Relatório (imprimir / PDF)](#relatório-imprimir--pdf)
- [Como interpretar os resultados](#como-interpretar-os-resultados)
- [Arquitetura](#arquitetura)
- [Backend: `painel.py`](#backend-painelpy)
- [API HTTP](#api-http)
- [Front-end: `index.html`, `comum.js` e `relatorio.html`](#front-end-indexhtml-comumjs-e-relatoriohtml)
- [Formato do resultado salvo](#formato-do-resultado-salvo)
- [Ambiente de teste atual](#ambiente-de-teste-atual)
- [Solução de problemas](#solução-de-problemas)
- [Limitações e próximos passos](#limitações-e-próximos-passos)

---

## Requisitos

| Item | Observação |
|---|---|
| Python 3.8+ | Só a biblioteca padrão. **Não precisa de `pip install`** |
| Binário `udpst` compilado | Procurado em `../udpst` (raiz do repositório), depois no `PATH`. Também pode ser passado com `--udpst` |
| Navegador | Qualquer um moderno (Chrome, Firefox) |
| Um servidor `udpst` acessível | Na mesma máquina ou em outra (porta UDP 24601) |

### Compilando o `udpst`

Método oficial (precisa de `cmake`; `libssl-dev` habilita a autenticação):

```bash
sudo apt install cmake gcc make libssl-dev
cd obudpst
cmake . && make          # gera ./udpst
```

Sem `cmake` e sem sudo dá para compilar direto com o `gcc`. A autenticação
por chave fica desativada:

```bash
mkdir -p /tmp/build && cd /tmp/build
cat > config.h <<'EOF'
#ifndef CONFIG_H
#define CONFIG_H
#define HAVE_GETIFADDRS
#define HAVE_MKFIFO
#define HAVE_SIOCGIFHWADDR
#define HAVE_SYSINFO_H
#define HAVE_TIMEGM
#define HAVE_WORKING_FORK
#define HAVE_SENDMMSG
#define HAVE_GSO
#define HAVE_RECVMMSG
#endif
EOF
S=~/obudpst
gcc -O2 -I. -I$S -DSYSCONFDIR='"/usr/local/etc"' -DLOCALSTATEDIR='"/usr/local/var/lib"' \
    -DLOGDIR='"/usr/local/var/log"' -DRUNDIR='"/usr/local/run"' \
    $S/udpst.c $S/udpst_control.c $S/udpst_data.c $S/udpst_srates.c $S/cJSON.c -o udpst -lm
cp udpst $S/udpst
```

---

## Como rodar

```bash
cd obudpst
python3 painel/painel.py
# Painel OB-UDPST em http://localhost:8091
```

Abra **http://localhost:8091** no navegador.

| Parâmetro | Padrão | Para quê |
|---|---|---|
| `--porta` | `8091` | Porta HTTP do painel. As portas 8080 e 8090 já estavam ocupadas na máquina de desenvolvimento |
| `--host` | `127.0.0.1` | Interface de escuta. Use `0.0.0.0` para que outras máquinas da rede abram o painel |
| `--udpst` | `../udpst` ou `PATH` | Caminho do binário `udpst` |

Para deixar rodando em segundo plano, mesmo depois de fechar o terminal:

```bash
cd obudpst/painel
setsid nohup python3 painel.py > painel.log 2>&1 < /dev/null &
```

Para parar: `kill <PID>` (veja o PID com `pgrep -af painel.py`).

> **Segurança:** o painel não tem login. Com `--host 0.0.0.0`, qualquer pessoa
> da rede consegue disparar testes (que geram até ~1 Gbps de tráfego) e
> ligar/desligar o servidor local. Use só em rede de laboratório.

---

## Como usar

1. **Servidor**: o IP ou hostname do servidor `udpst`, opcionalmente com
   porta (`host:porta`, ou `[ipv6]:porta`). A lista sugere os IPs do
   laboratório.
2. **Sentido**:
   - *Downstream*: o servidor envia e a máquina do painel recebe (`-d`).
   - *Upstream*: a máquina do painel envia e o servidor recebe (`-u`).
3. **Duração**: de 5 a 3600 segundos (`-t`). O padrão é 10.
4. **Sem jumbo (`-j`)**: marcado por padrão. **Deixe marcado** em redes com
   MTU 1500. Sem ele, acima de 1 Gbps o `udpst` tenta mandar datagramas jumbo
   e o teste falha com `GSO incompatible with IP fragmentation`. O servidor
   precisa estar com a mesma opção, senão recusa o teste.
5. **Opções de taxa (opcional)**: veja a próxima seção. Em branco, o teste
   usa a busca automática.
6. **Cenário de simulação (opcional)**: switches e valores de interferência
   que só são registrados no teste e no relatório. Veja
   [Cenário de simulação](#cenário-de-simulação-switches-com-interferência).
7. Clique em **Rodar teste**. Os indicadores, o gráfico e a tabela se
   atualizam a cada segundo enquanto o teste roda.

### O que aparece na tela

| Bloco | Conteúdo |
|---|---|
| Cabeçalho do teste | Sentido, servidor, data, duração, modo de taxa e o **comando exato** executado |
| Indicadores | Capacidade máxima (IP e L1/Ethernet), média, % entregue, pacotes perdidos (e fora de ordem/duplicados), RTT mínimo, variação de atraso máxima |
| Avisos | Linhas `ERROR` / `WARNING` do `udpst`, em destaque |
| Taxa recebida por segundo | Gráfico de linha em Mbps. No modo de taxa fixa, uma linha tracejada marca a taxa pedida |
| Variação de atraso | RTTVar e OWDVar máximos por segundo (ms acima do mínimo). Picos indicam fila |
| Por segundo | Tabela com os mesmos dados dos gráficos |
| Saída do udpst | Saída bruta completa (recolhida) |
| Cenário de simulação | Switches e interferências do teste, com botão **Editar**/**Adicionar switches** |
| Gerar relatório (cabeçalho do teste) | Abre o relatório do teste numa nova aba |
| Histórico | Todos os testes salvos (com colunas **Modo** e **Switches**). Clique para abrir, ou em **Apagar** para remover |
| Servidor local (canto superior) | Mostra se há um `udpst` servidor rodando nesta máquina, com botões **Ligar**/**Desligar** |

O tema claro ou escuro segue a configuração do sistema operacional.

---

## Opções de taxa (opcionais)

Ficam em **"Opções de taxa (opcional)"**, abaixo do formulário. A regra é:
**campo vazio = comportamento padrão**. Se nada for preenchido, o comando é
exatamente o mesmo de antes (`udpst -d|-u -t N [-j] <servidor>`).

| Campo | Opção do udpst | O que faz | Quando usar |
|---|---|---|---|
| **Taxa fixa (Mbps)** | `-I <índice>` | Envia o teste inteiro na mesma taxa, sem buscar o limite | Verificar a **qualidade** do link (perda e atraso) com uma carga conhecida, abaixo do limite. O README do projeto sugere ~90% da capacidade. `0` = teste de taxa mínima (~0,11 Mbps), para monitoramento contínuo |
| **Taxa inicial da busca (Mbps)** | `-I @<índice>` | Faz a busca automática começar nessa taxa em vez de ~0,11 Mbps | Encurtar a rampa de subida em links rápidos. A capacidade continua sendo buscada |
| **Banda máxima (Mbps)** | `-B <mbps>` | Informa ao servidor quanta banda o teste vai precisar | Só quando o **servidor** usa `-B` (controle de admissão). **Não limita a taxa** do teste, a menos que o servidor tenha sido compilado com `cmake -D RATE_LIMITING=ON` |

Regras e validações (feitas no backend):

- **Taxa fixa e taxa inicial são excludentes**, porque as duas usam `-I`. A
  tela desabilita uma quando a outra é preenchida, e a API recusa as duas
  juntas.
- Aceita vírgula ou ponto decimal (`300,5` ou `300.5`).
- Limites: taxa de 0 até o máximo da tabela (10.000 Mbps com `-j`, 72.000 Mbps
  sem `-j`); banda máxima de 1 a 32.767 Mbps (limite do cliente `udpst`).
- **Arredondamento:** o `udpst` não recebe Mbps, e sim um **índice** da
  tabela de taxas (`udpst -S`). O painel escolhe o índice com a taxa mais
  próxima da pedida e mostra a taxa efetiva no resultado (por exemplo,
  "taxa fixa de 300 Mbps (pedido: 300,4)").

### Tabela de taxas do udpst

| Índice | Taxa (L3/IP) |
|---|---|
| 0 | ~0,11 Mbps (um datagrama a cada 50 ms) |
| 1 a 999 | 1 a 999 Mbps (passo de 1 Mbps) |
| 1000 a ~1063 | 1 Gbps em diante, passo de 100 Mbps (1000 = 1 Gbps, 1001 = 1,1 Gbps, 1010 = 2 Gbps…) |
| acima disso | Passos maiores, e **diferentes com e sem `-j`**: com `-j` a tabela para em 10 Gbps; sem `-j` vai até 72 Gbps |

Como a parte alta muda com `-j`, o painel **não usa fórmula**. Na
inicialização ele executa `udpst -S` e `udpst -j -S` e guarda as duas
tabelas, para que a conversão sempre bata com o binário em uso.

---

## Cenário de simulação (switches com interferência)

Serve para **documentar um cenário simulado** junto com o teste. Por exemplo:
"este teste representa um caminho com 3 switches, com interferência de 15%,
3,5 dB e −72 dBm". O painel **não aplica nada na rede**: os valores não são
passados ao `udpst`, o comando do teste continua o mesmo e as medições
refletem a rede real. Eles aparecem no detalhe do teste, no histórico e no
**relatório**.

**Antes do teste**, em **"Cenário de simulação (opcional)"** no formulário:

1. Clique em **+ Adicionar switch** quantas vezes precisar (até 32).
2. Para cada switch, preencha:
   - **Nome**: o padrão é "Switch N"; pode ser trocado (ex.: "Switch core (SW3)");
   - **Interferência**: um número (aceita vírgula e valores negativos, como `-72`);
   - **Unidade**: texto livre de até 12 caracteres, com sugestões `%`, `dB`,
     `dBm`, `ms` e `Mbps`.
3. **Remover** apaga um switch. A lista continua preenchida para os próximos
   testes até você remover os itens.

**Depois do teste**, no bloco **"Cenário de simulação"** do detalhe, clique
em **Editar** (ou **Adicionar switches**), ajuste e clique em **Salvar**. É
útil quando o cenário só é definido na hora de montar o relatório. A
alteração é gravada no JSON do teste.

Validação (no backend): nome até 60 caracteres (vazio vira "Switch N"),
valor numérico finito obrigatório, unidade até 12 caracteres (letras,
números, espaço e `% / . - µ °`).

---

## Relatório (imprimir / PDF)

No detalhe de qualquer teste concluído, clique em **Gerar relatório**. Abre
uma nova aba com `relatorio.html?id=<id do teste>`, uma página em formato de
documento (sempre no tema claro). Use **Imprimir / Salvar PDF**, ou Ctrl+P,
e escolha "Salvar como PDF". A página já vem configurada para A4.

Conteúdo do relatório:

1. **Identificação do teste**: servidor, sentido, início/fim, duração, modo de
   taxa, `-B`, `-j`, versão do udpst, comando exato e status.
2. **Cenário de simulação**: tabela dos switches e interferências, com a
   observação de que os valores não foram aplicados na rede.
3. **Resultados**: capacidade máxima (IP, L1 e L2/Ethernet), média, %
   entregue, perdidos, fora de ordem/duplicados, RTT e atraso de ida mínimos,
   variações máximas e conexões.
4. **Gráficos**: taxa por segundo (com a taxa pedida tracejada, no modo de
   taxa fixa) e variação de atraso.
5. **Medições por segundo**: tabela. Em testes com mais de 60 segundos, as
   linhas são agrupadas (ex.: de 2 em 2 s) para caber no documento; o JSON do
   teste continua tendo todos os segundos.
6. **Avisos do udpst** (se houver) e **notas para interpretação**, com textos
   diferentes para busca automática e taxa fixa.

Um teste de 10 s gera um PDF de 3 páginas.

---

## Como interpretar os resultados

**Busca automática (padrão).** A taxa começa baixa e sobe (~200 Mbps por
segundo no início) até encontrar o limite do link. Depois o algoritmo fica
oscilando em volta do limite: sobe, detecta perda ou fila, recua e sobe de
novo. O resultado principal é a **capacidade máxima** (`Maximum Mbps(L3/IP)`).

**A perda no modo busca é esperada.** Para achar o limite, o teste precisa
passar um pouco dele. Por isso aparece uma perda pequena, sempre no trecho
saturado. Medições reais entre as máquinas do laboratório (link Gigabit):

| Situação | Resultado |
|---|---|
| Busca automática, 10 a 970 s | Máx. ~952–970 Mbps, perda **~0,3–0,4%**, só depois que a taxa chega ao teto |
| Taxa fixa de 500 e 900 Mbps (`-I`), nos dois sentidos | **0 pacotes perdidos**, 100% entregue |

Conclusão: o número absoluto de perdidos cresce com a duração do teste, mas a
**taxa** de perda fica constante. Para avaliar a qualidade da rede, use
**taxa fixa** abaixo do limite; numa rede saudável, a perda deve ser zero.

Ajustes do algoritmo testados (downstream, 20 s), caso se queira menos
perda no modo busca. Eles não estão no painel; use pela linha de comando:

| Configuração | Perdidos | Máximo |
|---|---|---|
| Padrão (`-A B -q 10 -L 30 -U 90`) | 4.984 | 970,5 |
| `-q 3` (reage com menos perda) | 3.588 | 970,4 |
| `-L 5 -U 10` (reage a fila menor) | 3.756 | 970,5 |
| `-A C` | 15.943 | 970,5 |

Nessa rede a fila chega a no máximo ~16 ms, então os limites padrão de atraso
(30/90 ms) nunca disparam e o algoritmo só reage à perda.

**Outras métricas:**
- **L1/Ethernet**: a mesma capacidade, somando o overhead de Ethernet. É a que
  se compara com a "velocidade do link" (~1000 Mbps num link Gigabit).
- **RTT mínimo / atraso de ida**: o atraso de ida (OWD) só é exato com os
  relógios do cliente e do servidor sincronizados (NTP/PTP). A *variação*
  (OWDVar) não depende disso.
- **Fora de ordem / duplicados**: devem ser 0 numa LAN.

---

## Arquitetura

```
┌───────────────┐   HTTP (JSON)    ┌─────────────────────┐  subprocess  ┌──────────┐  UDP 24601 +  ┌───────────────┐
│  Navegador    │ ───────────────▶ │  painel.py          │ ───────────▶ │  udpst   │ ────────────▶ │ servidor udpst│
│  index.html   │ ◀─────────────── │  (http.server)      │ ◀─────────── │ (cliente)│ ◀──────────── │ (outra máquina│
│               │  polling 0,5 s   │                     │  stdout      └──────────┘  portas       │  ou local)    │
└───────────────┘                  │  resultados/*.json  │  linha a linha              efêmeras     └───────────────┘
                                   └─────────────────────┘
```

- O **navegador** envia o pedido de teste e consulta o estado a cada 0,5 s
  enquanto o teste roda (3 s quando ocioso).
- O **painel.py** valida os parâmetros, executa o `udpst` como subprocesso,
  lê a saída linha a linha (o `udpst` escreve com `write()`, sem buffer, então
  cada segundo chega na hora) e transforma cada linha em dados estruturados.
- Ao terminar, o teste é salvo em `painel/resultados/<id>.json`.

---

## Backend: `painel.py`

Arquivo único (~430 linhas), só com a biblioteca padrão (`http.server`,
`subprocess`, `threading`, `re`, `json`).

### Principais partes

| Função / objeto | Responsabilidade |
|---|---|
| `main()` | Lê os argumentos, localiza o `udpst` (`achar_udpst`), carrega as tabelas de taxa e sobe o `ThreadingHTTPServer` |
| `carregar_tabelas()` | Executa `udpst -S` e `udpst -j -S` e guarda em `TABELAS[sem_jumbo]` a taxa (Mbps) de cada índice |
| `mbps_para_indice()` / `indice_para_mbps()` | Convertem Mbps ↔ índice da tabela (o índice com taxa mais próxima) |
| `ler_mbps()` | Lê um campo opcional em Mbps: vazio → `None`; aceita vírgula; valida a faixa |
| `validar_switches()` | Normaliza e valida a lista de switches do cenário de simulação (só metadados) |
| `atualizar_switches()` | Troca os switches de um teste já salvo (ou do teste em andamento) e regrava o JSON |
| `iniciar_teste(dados)` | Valida tudo (servidor, sentido, duração, opções de taxa, switches), cria o registro do teste e dispara `executar()` numa thread. Só **um teste por vez** (HTTP 409 se já houver outro) |
| `executar(teste)` | Monta o comando, roda o `udpst`, alimenta `interpretar_linha()` com cada linha e no fim define o status e salva o JSON |
| `interpretar_linha()` | Converte a saída de texto do `udpst` em campos, usando expressões regulares (veja abaixo) |
| `servidores_locais()` / `ligar_servidor()` / `desligar_servidor()` | Detectam (`pgrep`), iniciam (`udpst -v -j`, em nova sessão, com log em `painel/servidor_udpst.log`) e encerram (SIGTERM) o servidor `udpst` desta máquina |
| `Handler` | Rotas HTTP (veja [API HTTP](#api-http)). Serve só os arquivos estáticos de uma lista fixa (`ESTATICOS`) e ignora a *query string* (`?id=…`) |

### Montagem do comando

```
udpst -d|-u  -t <duração>  [-j]  [-I <índice> | -I @<índice>]  [-B <mbps>]  <servidor>
```

Os argumentos são passados como **lista** ao `subprocess` (sem shell). Além
disso, o servidor é validado por expressão regular
(`hostname | IPv4 | [IPv6]` com `:porta` opcional). Assim não há como injetar
comandos pelo formulário.

### Interpretação da saída

O painel lê a **saída de texto** do `udpst`, não a saída JSON (`-f json`).
Motivo: o JSON só é emitido no final do teste, enquanto o texto sai segundo
a segundo, o que permite o gráfico ao vivo. Linhas reconhecidas:

| Expressão | Linha do udpst | Vira |
|---|---|---|
| `RE_SUB` | `Sub-Interval[n](sec): …, Delivered(%): …, Loss/OoO/Dup: a/b/c, OWDVar(ms): min/méd/máx, RTTVar(ms): min/méd/máx, Mbps(L3/IP): …` | um item em `intervalos` |
| `RE_RESUMO` | `Downstream Summary Delivered(%): …` | `resumo.entregue`, `perda`, `mbps_media`, `rtt_max`… |
| `RE_MINIMO` | `… Minimum One-Way Delay(ms): …, Round-Trip Time(ms): …, Active Connections: …` | `resumo.owd_min`, `rtt_min`, `conexoes` |
| `RE_MAXIMO` | `… Maximum Mbps(L3/IP): …, Mbps(L2/Eth): …, Mbps(L1/Eth): …` | `resumo.mbps_max`, `mbps_l2`, `mbps_l1` |
| contém `ERROR`/`WARNING` | avisos do udpst | `avisos[]` |

Um teste é marcado como **concluído** se o `udpst` sair com código 0 **e**
tiver informado a capacidade máxima. Em qualquer outro caso, é marcado como
**erro**, e a saída e os avisos ficam salvos para diagnóstico.

> Se uma versão futura do `udpst` mudar o formato dessas linhas, basta
> ajustar as expressões `RE_*` no topo do arquivo.

---

## API HTTP

Todas as respostas são JSON. Os erros vêm como `{"erro": "mensagem"}`, com
HTTP 400 (dado inválido), 404 ou 409 (conflito).

| Método | Rota | Descrição |
|---|---|---|
| `GET` | `/` | A página (`index.html`) |
| `GET` | `/relatorio.html?id=<id>` | Relatório de um teste |
| `GET` | `/comum.js` | JavaScript compartilhado |
| `GET` | `/api/estado` | Teste em andamento (`atual`, ou `null`), servidores udpst locais, caminho do binário e limites de taxa |
| `GET` | `/api/testes` | Lista de todos os testes salvos (mais recente primeiro) |
| `GET` | `/api/testes/<id>` | Um teste salvo |
| `POST` | `/api/testes` | Inicia um teste (corpo abaixo). Responde `{"id": …}` |
| `POST` | `/api/testes/<id>/switches` | Corpo `{"switches": [...]}`. Substitui os switches do teste. Responde a lista normalizada |
| `DELETE` | `/api/testes/<id>` | Apaga um teste do histórico |
| `POST` | `/api/servidor/ligar` | Inicia `udpst -v -j` local (409 se já houver um) |
| `POST` | `/api/servidor/desligar` | Corpo `{"pid": N}`. Encerra um servidor udpst local |

Corpo do `POST /api/testes`:

```json
{
  "servidor": "192.168.140.58",
  "sentido": "downstream",
  "duracao": 10,
  "sem_jumbo": true,
  "taxa_fixa": "",
  "taxa_inicial": "",
  "banda_max": "",
  "switches": [
    { "nome": "Switch acesso (SW1)", "valor": "15", "unidade": "%" },
    { "nome": "Switch agregação (SW2)", "valor": "3,5", "unidade": "dB" }
  ]
}
```

`taxa_fixa`, `taxa_inicial`, `banda_max` e `switches` são opcionais: ausentes
ou `""`/`[]` significam "não usar".

Exemplos com `curl`:

```bash
# busca automática (padrão)
curl -X POST localhost:8091/api/testes \
  -d '{"servidor":"192.168.140.58","sentido":"downstream","duracao":10,"sem_jumbo":true}'

# taxa fixa de 500 Mbps, upstream
curl -X POST localhost:8091/api/testes \
  -d '{"servidor":"192.168.140.58","sentido":"upstream","duracao":10,"sem_jumbo":true,"taxa_fixa":"500"}'

# trocar os switches de um teste já feito
curl -X POST localhost:8091/api/testes/20261208-084936-e512/switches \
  -d '{"switches":[{"nome":"Switch core (SW3)","valor":"-72","unidade":"dBm"}]}'

# acompanhar / listar
curl localhost:8091/api/estado
curl localhost:8091/api/testes
```

---

## Front-end: `index.html`, `comum.js` e `relatorio.html`

HTML + CSS + JavaScript puro, sem bibliotecas nem build. Os arquivos são
servidos do disco a cada requisição, então **alterações neles valem ao
recarregar a página**, sem reiniciar o `painel.py`.

**`comum.js`** (compartilhado pelas duas páginas): `el()`/`svgEl()` (criação
de elementos), `fmt()`/`dataHora()` (formatação pt-BR), `api()` (fetch +
erros), `escala()` + `desenharLinhas()` (gráfico SVG), `modoTaxa()`,
`versaoUdpst()` e as funções do cenário de simulação: `editorSwitches()` (o
editor de linhas usado no formulário e no detalhe, com
`obter()`/`definir()`/`limpar()`), `tabelaSwitches()` (tabela somente
leitura) e `resumoSwitches()`/`textoInterferencia()`.

**`index.html`**:

| Parte | Como funciona |
|---|---|
| Estado | `selecionado` (id exibido), `historico`, `atual` (teste rodando), `estadoServ` |
| Atualização | `poll()` consulta `/api/estado` a cada 0,5 s durante um teste (3 s ocioso). `agendar()` garante um único ciclo de polling |
| Formulário | No envio, faz `POST /api/testes` com os campos; erros da API aparecem abaixo do formulário |
| Opções de taxa | `atualizarOpts()` desabilita taxa fixa/inicial mutuamente e mostra um resumo no título recolhido; **Limpar** zera os três campos |
| Cenário (formulário) | `swForm = editorSwitches(...)`; no envio, `swForm.obter()` valida e manda a lista em `switches` |
| `cardCenario(t)` | Bloco "Cenário de simulação" do detalhe: tabela + **Editar** → editor + **Salvar** (`POST /api/testes/<id>/switches`). Não editável enquanto o teste roda |
| `renderDetalhe(t)` | Monta o cabeçalho, os indicadores, os avisos, os gráficos, a tabela por segundo e a saída bruta do teste selecionado |
| `modoTaxa(t)` | Texto do modo ("busca automática", "taxa fixa de X Mbps", "busca a partir de X Mbps"). Testes antigos, sem o campo `taxa`, aparecem como busca automática |
| `desenharLinhas()` | Gráfico de linha em **SVG desenhado à mão**: escala Y "redonda" (`escala()`), grade discreta, linhas de 2 px, marcadores, linha de referência tracejada opcional, *crosshair* + *tooltip* ao passar o mouse. Redesenha ao redimensionar a janela |
| `renderHistorico()` | Tabela do histórico (colunas **Modo** e **Switches**, com o resumo no *tooltip*); clique abre, **Apagar** remove |
| `renderServidor()` | Status e botões do servidor udpst local |
| Segurança | Todo texto vindo do udpst ou da API é inserido com `textContent`/nós de texto (nunca `innerHTML`) |
| Visual | Paleta por variáveis CSS (`--series-1`, `--surface-1`…), com tema claro e escuro via `prefers-color-scheme`; números com `tabular-nums` |

**`relatorio.html`**: lê o `id` da URL, busca `GET /api/testes/<id>` e monta
o documento em `montar(t)`, com as seções descritas em
[Relatório](#relatório-imprimir--pdf). `tabelaMedicoes()` agrupa as linhas
quando há mais de 60 segundos. O CSS `@media print` / `@page { size: A4 }`
esconde os botões e ajusta as margens para impressão.

---

## Formato do resultado salvo

`painel/resultados/<AAAAMMDD-HHMMSS-xxxx>.json`:

```json
{
  "id": "20261208-083555-5d88",
  "servidor": "192.168.140.58",
  "sentido": "downstream",
  "duracao": 10,
  "sem_jumbo": true,
  "taxa": { "modo": "fixa", "mbps_pedido": 500.0, "indice": 500, "mbps_efetivo": 500.0 },
  "switches": [
    { "nome": "Switch acesso (SW1)", "valor": 15.0, "unidade": "%" }
  ],
  "banda_max": null,
  "inicio": "2026-12-08T08:35:55",
  "fim": "2026-12-08T08:36:05",
  "status": "concluido",
  "comando": "udpst -d -t 10 -j -I 500 192.168.140.58",
  "codigo_saida": 0,
  "intervalos": [
    { "n": 1, "seg": 1.0, "entregue": 100.0, "perda": 0, "fora_ordem": 0, "dup": 0,
      "owd_min": 0, "owd_med": 0, "owd_max": 0,
      "rtt_min": 0, "rtt_med": 0, "rtt_max": 0, "mbps": 475.42 }
  ],
  "resumo": {
    "entregue": 100.0,
    "perda": 0,
    "fora_ordem": 0,
    "dup": 0,
    "owd_max": 3,
    "rtt_max": 1,
    "mbps_media": 497.45,
    "owd_min": 3,
    "rtt_min": 0,
    "conexoes": 1,
    "mbps_max": 500.04,
    "mbps_l2": 505.64,
    "mbps_l1": 507.24
  },
  "avisos": [],
  "saida": ["UDP Speed Test", "Software Ver: 9.1.1, …", "…"]
}
```

- `taxa.modo`: `"auto"` (busca automática), `"fixa"` (`-I`) ou `"inicial"` (`-I @`).
- `switches`: cenário de simulação (só registro). Testes antigos não têm
  esse campo, e isso equivale a lista vazia.
- Unidades: taxas em Mbps; atrasos em ms; `entregue` em %; `perda`,
  `fora_ordem` e `dup` em pacotes.
- `resultados/` e `servidor_udpst.log` estão no `.gitignore` da pasta.

---

## Ambiente de teste atual

| Máquina | IP | O que roda |
|---|---|---|
| Máquina de desenvolvimento (Pedro) | `192.168.140.48` | Painel (TCP **8091**) e servidor `udpst -v -j` (UDP **24601**) |
| PC de teste da plataforma (`XGM-032544LN`, usuário `crr`, Ubuntu 24.04) | `192.168.140.58` | `udpst` compilado em `~/obudpst` (v9.1.1, com autenticação disponível); servidor `udpst -v -j -x` (daemon, UDP **24601**), log em `~/obudpst/udpst_servidor.log` |

O link entre as duas máquinas é Gigabit (MTU 1500). Capacidade medida:
**~952–970 Mbps** (L3/IP), ~966–984 Mbps em L1/Ethernet.

Acesso ao PC de teste: VNC na porta 5903. O SSH aceita só chave pública. As
credenciais não ficam neste documento.

Portas que o firewall do servidor precisa liberar: **UDP 24601** (controle) e,
se o *Null request* não for suficiente (ex.: atrás de PAT), as portas
efêmeras **UDP 32768–60999**.

---

## Solução de problemas

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| `Binário udpst não encontrado` ao iniciar o painel | Projeto não compilado | Compile (veja [Requisitos](#requisitos)) ou use `--udpst /caminho/udpst` |
| `OSError: [Errno 98] Address already in use` | Porta HTTP ocupada | `--porta <outra>` |
| `ERROR: GSO incompatible with IP fragmentation` | Jumbo acima de 1 Gbps numa rede MTU 1500 | Marque **Sem jumbo (-j)** e rode o servidor com `-j` |
| Teste recusado ou sem resposta do servidor | Servidor desligado, `-j` diferente entre cliente e servidor, firewall | Confira `pgrep -a udpst` no servidor, se ambos usam `-j`, e as portas UDP |
| `Incoming traffic has completely stopped` no meio do teste | Queda de rede ou o servidor parou | Veja o log do servidor no horário do evento |
| Muita perda em teste de **taxa fixa** | Taxa acima da capacidade do link, ou problema real na rede | Repita com taxa menor (ex.: 50–90% do máximo medido) |
| Botão "Rodar teste" desabilitado | Já existe um teste em andamento | Aguarde terminar (só um teste por vez) |
| Página sem atualizar ("Sem conexão com o painel") | `painel.py` parado | Reinicie o `painel.py` |

---

## Limitações e próximos passos

- **Um teste por vez** e **sem fila**: um novo pedido durante um teste é recusado.
- Sem cancelamento de teste em andamento pela interface.
- Opções do udpst ainda não expostas: múltiplas conexões/servidores (`-C`),
  algoritmo e limiares (`-A`, `-q`, `-L`, `-U`), DSCP/ECN (`-m`), autenticação
  (`-a`/`-K`), IPv4/IPv6 forçado (`-4`/`-6`).
- Sem autenticação no painel (só para uso em laboratório).
- Não importa os JSONs gerados fora do painel (`udpst -f json`). Seria uma
  extensão simples de `carregar_todos()`.
- Testes agendados ou periódicos (ex.: taxa mínima `-I 0` a cada X minutos,
  para monitoramento) poderiam ser adicionados com uma thread de agendamento
  no `painel.py`.
