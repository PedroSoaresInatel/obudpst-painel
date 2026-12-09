/* Painel OB-UDPST: código compartilhado entre o painel (index.html) e o relatório (relatorio.html).
   Utilidades de DOM/formatação, acesso à API, gráfico de linhas em SVG e descrições de testes. */
"use strict";

function el(tag, attrs = {}, ...filhos) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const f of filhos) if (f != null) e.append(f instanceof Node ? f : document.createTextNode(String(f)));
  return e;
}
const svgEl = (tag, attrs = {}) => {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
};
const fmt = (n, d = 0) => n == null || isNaN(n) ? "–" : Number(n).toLocaleString("pt-BR", { minimumFractionDigits: d, maximumFractionDigits: d });
const dataHora = (iso) => iso ? new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "medium" }) : "–";
const nomeSentido = (s) => s === "upstream" ? "Upstream" : "Downstream";

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.erro || r.statusText);
  return j;
}

/* ---------- gráfico de linhas (SVG) ---------- */
function escala(v) {
  // passo "redondo" (1, 2, 2,5, 5 × 10^n) para ~4 divisões
  const bruto = Math.max(v, 1) / 4, p = Math.pow(10, Math.floor(Math.log10(bruto)));
  const passo = [1, 2, 2.5, 5, 10].map(k => k * p).find(k => k >= bruto);
  return { passo, max: passo * Math.ceil(Math.max(v, 1) / passo) };
}
function desenharLinhas(container, { xs, series, unidade, xMax, casas = 0, referencia = null }) {
  container.textContent = "";
  const W = Math.max(container.clientWidth, 300), H = 260;
  const m = { l: 52, r: 16, t: 26, b: 28 };
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img" });
  const tip = el("div", { class: "tip" });
  container.append(svg, tip);
  const todos = series.flatMap(s => s.values).filter(v => v != null);
  const { passo: yPasso, max: yMax } = escala(Math.max(1, referencia ? referencia.valor : 0, ...todos) * 1.02);
  const xmx = Math.max(xMax || 0, ...xs, 1);
  const X = (x) => m.l + (x / xmx) * (W - m.l - m.r);
  const Y = (y) => H - m.b - (y / yMax) * (H - m.t - m.b);
  // grade + eixo Y
  for (let v = 0; v <= yMax + 1e-9; v += yPasso) {
    const y = Y(v);
    svg.append(svgEl("line", { x1: m.l, x2: W - m.r, y1: y, y2: y, stroke: "var(--grid)", "stroke-width": 1 }));
    const t = svgEl("text", { x: m.l - 8, y: y + 4, "text-anchor": "end" }); t.textContent = fmt(v); svg.append(t);
  }
  const tu = svgEl("text", { x: m.l - 8, y: m.t - 14, "text-anchor": "end" }); tu.textContent = unidade; svg.append(tu);
  // eixo X (segundos)
  const passo = xmx <= 12 ? 1 : xmx <= 30 ? 5 : xmx <= 120 ? 10 : Math.ceil(xmx / 10 / 10) * 10;
  for (let x = passo; x <= xmx; x += passo) {
    const t = svgEl("text", { x: X(x), y: H - m.b + 16, "text-anchor": "middle" }); t.textContent = x + "s"; svg.append(t);
  }
  svg.append(svgEl("line", { x1: m.l, x2: W - m.r, y1: H - m.b, y2: H - m.b, stroke: "var(--text-secondary)", "stroke-opacity": .4 }));
  // linha de referência (ex.: taxa fixa pedida)
  if (referencia) {
    const yr = Y(referencia.valor);
    svg.append(svgEl("line", { x1: m.l, x2: W - m.r, y1: yr, y2: yr, stroke: "var(--text-secondary)", "stroke-width": 1, "stroke-dasharray": "5 4" }));
    const tr = svgEl("text", { x: W - m.r, y: yr - 6, "text-anchor": "end" }); tr.textContent = referencia.rotulo; svg.append(tr);
  }
  // séries
  for (const s of series) {
    const pts = xs.map((x, i) => s.values[i] == null ? null : [X(x), Y(s.values[i])]).filter(Boolean);
    if (!pts.length) continue;
    svg.append(svgEl("path", { d: "M" + pts.map(p => p.join(",")).join("L"), fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    for (const [px, py] of pts) svg.append(svgEl("circle", { cx: px, cy: py, r: 3, fill: s.color, stroke: "var(--surface-1)", "stroke-width": 2 }));
  }
  // crosshair + tooltip
  const cross = svgEl("line", { y1: m.t, y2: H - m.b, stroke: "var(--text-secondary)", "stroke-opacity": .5, "stroke-dasharray": "3 3", visibility: "hidden" });
  svg.append(cross);
  const hit = svgEl("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" });
  svg.append(hit);
  hit.addEventListener("pointermove", (ev) => {
    if (!xs.length) return;
    const r = svg.getBoundingClientRect();
    const px = (ev.clientX - r.left) * (W / r.width);
    let i = 0, best = Infinity;
    xs.forEach((x, k) => { const d = Math.abs(X(x) - px); if (d < best) { best = d; i = k; } });
    cross.setAttribute("x1", X(xs[i])); cross.setAttribute("x2", X(xs[i])); cross.setAttribute("visibility", "visible");
    tip.textContent = "";
    tip.append(el("div", { class: "meta" }, `${fmt(xs[i], 0)} s`));
    for (const s of series) {
      const sw = el("span", { class: "dot", style: `background:${s.color}` });
      tip.append(el("div", { class: "row" }, sw, el("b", {}, `${fmt(s.values[i], casas)} ${unidade}`), ` ${series.length > 1 ? s.nome : ""}`));
    }
    tip.style.display = "block";
    const tx = (X(xs[i]) / W) * r.width;
    tip.style.left = Math.min(tx + 12, r.width - tip.offsetWidth - 4) + "px";
    tip.style.top = "8px";
  });
  hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); tip.style.display = "none"; });
}

/* Descrição do modo de taxa de um teste (testes antigos não têm o campo "taxa" = busca automática). */
function modoTaxa(t, curto = false) {
  const x = t.taxa || { modo: "auto" };
  const arred = x.mbps_pedido != null && Math.abs(x.mbps_pedido - x.mbps_efetivo) > 1e-9
    ? ` (pedido: ${fmt(x.mbps_pedido, 2)})` : "";
  const casas = x.mbps_efetivo != null && x.mbps_efetivo < 1 ? 2 : 0;
  if (x.modo === "fixa") return curto ? `Fixa ${fmt(x.mbps_efetivo, casas)} Mbps` : `taxa fixa de ${fmt(x.mbps_efetivo, casas)} Mbps${arred}`;
  if (x.modo === "inicial") return curto ? `Busca desde ${fmt(x.mbps_efetivo, casas)} Mbps` : `busca a partir de ${fmt(x.mbps_efetivo, casas)} Mbps${arred}`;
  return curto ? "Busca automática" : "busca automática";
}

/* ---------- Cenário de simulação: switches com interferência ----------
   Só metadados: o painel guarda e mostra os valores (no teste e no relatório),
   mas não aplica nenhuma interferência na rede. */
const UNIDADES_SUGERIDAS = ["%", "dB", "dBm", "ms", "Mbps"];

const fmtValor = (v) => v == null || isNaN(v) ? "–" : Number(v).toLocaleString("pt-BR", { maximumFractionDigits: 3 });
const textoInterferencia = (sw) => `${fmtValor(sw.valor)}${sw.unidade ? " " + sw.unidade : ""}`;
const resumoSwitches = (lista) => !lista || !lista.length ? "" :
  lista.map(sw => `${sw.nome}: ${textoInterferencia(sw)}`).join(" · ");

/* Editor de lista de switches (nome, valor, unidade livre com sugestões).
   Retorna { obter(), definir(lista), limpar() }. obter() lança Error se houver valor inválido. */
function editorSwitches(container, aoMudar = () => {}) {
  const idLista = "unidades-" + Math.random().toString(36).slice(2, 8);
  const linhas = el("div", { class: "sw-linhas" });
  const dl = el("datalist", { id: idLista }, ...UNIDADES_SUGERIDAS.map(u => el("option", { value: u })));
  const btnAdd = el("button", { type: "button", class: "small", onclick: () => { adicionar(); aoMudar(); } }, "+ Adicionar switch");
  container.textContent = "";
  container.append(linhas, dl, btnAdd);

  function adicionar(sw = {}) {
    const n = linhas.children.length + 1;
    const nome = el("input", { type: "text", class: "sw-nome", maxlength: "60", placeholder: `Switch ${n}`, "aria-label": "Nome do switch" });
    const valor = el("input", { type: "text", inputmode: "decimal", class: "sw-valor", placeholder: "valor", "aria-label": "Valor da interferência" });
    const unidade = el("input", { type: "text", class: "sw-unidade", list: idLista, maxlength: "12", placeholder: "unidade", "aria-label": "Unidade" });
    nome.value = sw.nome ?? `Switch ${n}`;
    valor.value = sw.valor != null ? String(sw.valor).replace(".", ",") : "";
    unidade.value = sw.unidade ?? "%";
    const linha = el("div", { class: "sw-linha" },
      el("span", { class: "sw-icone", "aria-hidden": "true" }, "⇄"), nome,
      el("span", { class: "sw-rot" }, "interferência"), valor, unidade,
      el("button", { type: "button", class: "small", title: "Remover switch", onclick: () => { linha.remove(); aoMudar(); } }, "Remover"));
    for (const i of [nome, valor, unidade]) i.addEventListener("input", aoMudar);
    linhas.append(linha);
  }

  return {
    obter() {
      return [...linhas.children].map((linha, i) => {
        const [nome, valor, unidade] = linha.querySelectorAll("input");
        const bruto = valor.value.trim().replace(",", ".");
        const v = Number(bruto);
        if (bruto === "" || !isFinite(v)) throw new Error(`Switch ${i + 1}: informe o valor da interferência (número).`);
        return { nome: nome.value.trim() || `Switch ${i + 1}`, valor: v, unidade: unidade.value.trim() };
      });
    },
    definir(lista) { linhas.textContent = ""; for (const sw of lista || []) adicionar(sw); aoMudar(); },
    limpar() { linhas.textContent = ""; aoMudar(); },
  };
}

/* Tabela (somente leitura) dos switches de um teste. */
function tabelaSwitches(lista) {
  if (!lista || !lista.length) return el("p", { class: "meta" }, "Nenhum switch informado para este teste.");
  return el("table", { class: "sw-tabela" },
    el("thead", {}, el("tr", {}, el("th", {}, "#"), el("th", {}, "Switch"), el("th", { class: "num" }, "Interferência"))),
    el("tbody", {}, ...lista.map((sw, i) => el("tr", {},
      el("td", {}, i + 1), el("td", {}, sw.nome), el("td", { class: "num" }, textoInterferencia(sw))))));
}

/* Versão do udpst, lida da saída ("Software Ver: 9.1.1, ..."). */
function versaoUdpst(t) {
  const l = (t.saida || []).find(x => x.startsWith("Software Ver:"));
  const m = l && l.match(/Software Ver: ([^,]+)/);
  return m ? m[1] : null;
}
