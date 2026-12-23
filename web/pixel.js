// Edito Drone — pixel art animada (dronetools/pixel): escolher um quadro, marcar o que há nele por cima da foto e ver a cena
// em pixel art ao lado, na hora. O servidor desenha os quadros no tamanho da grade (216x384) e a tela só amplia.
// Usa de app.js: $, $$, E, api, arq, enc, esc, aviso, abrir, vazio, rodar, fmtS, guardado, guardar.

const PX = { pasta: null, d: null, doc: null, id: 0, sel: null, tool: null, pend: null, passos: [], refaz: [], vista: null,
  amostra: 0, tAmostra: 0, tSalvar: 0, quadros: null, toca: 0, n: 60, carga: 0 };
const pxTipo = m => PX.d.tipos[m.tipo];
const pxMarca = id => PX.doc?.marcas.find(m => m.id === id);
const pxLigada = () => $("#aba-pixel").classList.contains("ativa") && !!PX.doc;
const pxDist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
const pxCopia = v => JSON.parse(JSON.stringify(v));

async function carregarPixel() {
  const pasta = E.pasta, n = ++PX.carga;
  if (!pasta) { $("#px-inicio").hidden = false; $("#px-editor").hidden = true; return vazio($("#px-cenas"), "Escolha um voo primeiro."); }
  if (PX.pasta !== pasta) { pxFechar(); PX.d = null; }
  try { PX.d = await api(`/api/pixel?pasta=${enc(pasta)}`); } catch (e) { return aviso(e.message); }
  if (n !== PX.carga) return;
  PX.pasta = pasta;
  pxCenas(); pxTakes();
  if (PX.doc) {                       // já editando: só atualiza o que foi exportado
    const d = PX.d.cenas.find(c => c.id === PX.doc.id);
    if (d) { PX.doc.prontas = d.prontas; pxProntas(); }
  }
}

// ------------------------------------------------------------------ a lista e a cena nova
function pxCenas() {
  const box = $("#px-cenas"), l = PX.d.cenas;
  if (!l.length) return vazio(box, "Nenhuma cena ainda neste voo. Escolha um quadro abaixo para começar.");
  box.innerHTML = l.map(c => `<div class="px-card" data-id="${c.id}"><button class="px-abrir" title="abrir"${c.mini ? ` style="background-image:url('${arq(c.mini.rel, c.mini.mtime)}')"` : ""}></button>
    <div><b>${esc(c.nome)}</b><small class="mudo">${c.marcas.length} marca${c.marcas.length === 1 ? "" : "s"}${c.prontas.length ? " · exportada" : ""}</small>
    <button class="sec mini" data-apagar>apagar</button></div></div>`).join("");
  $$(".px-card", box).forEach(el => {
    const c = l.find(x => x.id === el.dataset.id);
    $(".px-abrir", el).onclick = () => pxAbrir(c);
    $("[data-apagar]", el).onclick = async () => {
      if (!confirm(`Apagar a cena "${c.nome}" e o que foi marcado nela? Não dá para desfazer. Os vídeos já exportados ficam.`)) return;
      try { await api("/api/pixel/apagar", { pasta: PX.pasta, id: c.id }); carregarPixel(); } catch (e) { aviso(e.message); }
    };
  });
}
function pxTakes() {
  const sel = $("#px-take"), antes = sel.value, l = PX.d.takes, op = t => `<option value="${esc(t.arquivo)}">${esc(t.arquivo)}</option>`;
  const cima = l.filter(t => t.de_cima), resto = l.filter(t => !t.de_cima);
  sel.innerHTML = `<option value="">escolha um take…</option>` + (cima.length ? `<optgroup label="Vistos de cima">${cima.map(op).join("")}</optgroup><optgroup label="Os outros">${resto.map(op).join("")}</optgroup>`
    : resto.map(op).join(""));
  sel.value = l.some(t => t.arquivo === antes) ? antes : "";
  if (!sel.value) $("#px-novo").hidden = true;
}
$("#px-take").onchange = async () => {
  const a = $("#px-take").value, t = PX.d.takes.find(x => x.arquivo === a);
  $("#px-novo").hidden = !a;
  if (!a) return;
  try {
    const i = PX.take = await api(`/api/pixel/take?pasta=${enc(PX.pasta)}&arquivo=${enc(a)}`);
    if ($("#px-take").value !== a) return;
    const r = $("#px-t"), deitado = i.largura > i.altura;
    r.max = Math.max(0, i.duracao - 0.3).toFixed(2); r.value = t?.t ?? i.duracao / 2;
    $("#px-aviso-cima").hidden = t?.de_cima !== false;      // sem triagem não dá para saber
    $("#l-px-modo").hidden = !deitado; $("#px-modo").value = "0"; $("#px-x").value = 0.5;
    pxQuadro();
  } catch (e) { aviso(e.message); }
};
function pxQuadro() {
  const t = +$("#px-t").value, img = $("#px-quadro");
  $("#px-t-v").textContent = fmtS(t);
  const url = `/api/cor/quadro?pasta=${enc(PX.pasta)}&arquivo=${enc($("#px-take").value)}&t=${t}`;
  if (img.dataset.url !== url) { img.dataset.url = url; img.classList.add("carregando"); img.onload = () => img.classList.remove("carregando"); img.src = url; }
  const i = PX.take, deitado = i.largura > i.altura, giro = +$("#px-modo").value;
  $("#l-px-x").hidden = !deitado || !!giro;
  const caixa = $("#px-recorte"), L = Math.min(1, i.altura * 9 / 16 / i.largura);
  caixa.hidden = !deitado || !!giro;
  caixa.style.cssText = `left:${(1 - L) * +$("#px-x").value * 100}%;width:${L * 100}%`;
}
$("#px-t").oninput = () => { $("#px-t-v").textContent = fmtS(+$("#px-t").value); };
$("#px-t").onchange = $("#px-x").oninput = $("#px-modo").onchange = pxQuadro;
$("#bt-px-criar").onclick = async ev => {
  const b = ev.target; b.disabled = true;
  try {
    const d = await api("/api/pixel/criar", { pasta: PX.pasta, arquivo: $("#px-take").value, t: +$("#px-t").value, girar: +$("#px-modo").value, x: +$("#px-x").value });
    PX.d.cenas.unshift(d);
    pxAbrir(d);
  } catch (e) { aviso(e.message); }
  b.disabled = false;
};

// ------------------------------------------------------------------ abrir, guardar, desfazer
function pxAbrir(d) {
  PX.doc = pxCopia(d); PX.sel = PX.pend = null; PX.passos = []; PX.refaz = [];
  PX.vista = [0, 0, ...PX.d.grade];
  PX.id = Math.max(0, ...PX.doc.marcas.map(m => m.id));
  $("#px-inicio").hidden = $("#px-sobre").hidden = true; $("#px-editor").hidden = false;
  $("#px-nome").value = d.nome;
  $("#px-foto").setAttribute("href", `/api/pixel/foto?pasta=${enc(PX.pasta)}&id=${d.id}`);
  const grupos = {};
  for (const [k, t] of Object.entries(PX.d.tipos)) (grupos[t.grupo] ||= []).push([k, t]);
  $("#px-tools").innerHTML = `<div class="px-grupo"><button data-tool="">↖ Selecionar</button></div>` + Object.entries(grupos).map(([g, l]) =>
    `<div class="px-grupo"><small>${g}</small>${l.map(([k, t]) => `<button data-tool="${k}" title="${esc(t.dica || "")}"><i style="background:${t.tela}"></i>${t.nome}</button>`).join("")}</div>`).join("");
  $$("#px-tools button").forEach(b => b.onclick = () => pxFerramenta(b.dataset.tool || null));
  $("#px-gif").checked = guardado("px-gif", true);
  const tem = !!E.inicio?.marca?.marca;
  $("#px-marca").disabled = !tem; $("#px-marca").checked = tem && guardado("px-marca", true);
  pxFerramenta(PX.doc.marcas.length ? null : "mar");
  pxProntas(); pxAmostra(0);
}
function pxFechar() {
  if (!PX.doc) return;
  pxGuardarJa(); pxParar();
  PX.doc = null; PX.quadros = null;
  $("#px-inicio").hidden = $("#px-sobre").hidden = false; $("#px-editor").hidden = true;
}
$("#bt-px-voltar").onclick = async () => { const espera = PX.salvando; pxFechar(); await (PX.salvando || espera); carregarPixel(); };
// antes de cada mudança: o estado anterior vai para o desfazer
function pxPasso() {
  PX.passos.push(JSON.stringify([PX.doc.marcas, PX.doc.ajustes]));
  if (PX.passos.length > 100) PX.passos.shift();
  PX.refaz = [];
}
function pxVoltar(de, para) {
  if (!de.length || PX.pend) return;
  para.push(JSON.stringify([PX.doc.marcas, PX.doc.ajustes]));
  [PX.doc.marcas, PX.doc.ajustes] = JSON.parse(de.pop());
  if (!pxMarca(PX.sel)) PX.sel = null;
  pxMudou();
}
$("#bt-px-desfazer").onclick = () => pxVoltar(PX.passos, PX.refaz);
$("#bt-px-refazer").onclick = () => pxVoltar(PX.refaz, PX.passos);
function pxMudou(painel = true) {
  pxParar(); PX.quadros = null;
  pxDesenhar(); if (painel) pxPainel();
  pxAmostra();
  clearTimeout(PX.tSalvar); PX.tSalvar = setTimeout(pxGuardarJa, 900);
}
function pxGuardarJa() {
  if (!PX.tSalvar || !PX.doc) return PX.salvando;
  clearTimeout(PX.tSalvar); PX.tSalvar = 0;
  const { id, marcas, ajustes, nome } = PX.doc;
  return PX.salvando = api("/api/pixel/salvar", { pasta: PX.pasta, id, marcas, ajustes, nome }).catch(e => aviso(`não consegui guardar: ${e.message}`));
}
$("#px-nome").onchange = ev => { PX.doc.nome = ev.target.value.trim() || PX.doc.nome; ev.target.value = PX.doc.nome; PX.tSalvar ||= 1; pxGuardarJa(); };
window.addEventListener("beforeunload", () => { if (PX.tSalvar) pxGuardarJa(); });

// ------------------------------------------------------------------ o desenho das marcas sobre a foto
function pxForma(m, viva) {
  const t = pxTipo(m), p = m.pts, s = p.map(q => q.join(",")).join(" "), c = t.tela, on = viva ? " viva" : "";
  const seta = (a, b) => {
    const g = Math.atan2(b[1] - a[1], b[0] - a[0]), l = Math.min(6, pxDist(a, b) * .45), q = d => `${b[0] - l * Math.cos(g + d)},${b[1] - l * Math.sin(g + d)}`;
    return `<polyline points="${q(.5)} ${b.join(",")} ${q(-.5)}"/>`;
  };
  let d;
  if (t.gesto === "area") d = `<polygon points="${s}" fill="${c}" fill-opacity="${viva ? .3 : .16}"/>`;
  else if (t.gesto === "ponto") d = `<circle cx="${p[0][0]}" cy="${p[0][1]}" r="3.4" fill="${c}" fill-opacity=".45"/>`;
  else if (t.gesto === "raio") d = `<circle cx="${p[0][0]}" cy="${p[0][1]}" r="${pxDist(p[0], p[1])}" fill="${c}" fill-opacity=".22"/>`;
  else {
    const larg = m.larg ? `<polyline points="${s}" style="stroke-width:${m.larg};stroke-opacity:.3;vector-effect:none"/>` : "";
    d = `${larg}<polyline class="pega" points="${s}"/><polyline points="${s}"/>${m.larg ? "" : seta(p[p.length - 2], p[p.length - 1])}`;
  }
  return `<g class="px-m${on}" data-id="${m.id}" stroke="${c}">${d}</g>`;
}
function pxDesenhar() {
  const doc = PX.doc, sel = pxMarca(PX.sel), k = PX.vista[2] / PX.d.grade[0], pe = PX.pend;
  $("#px-svg").setAttribute("viewBox", PX.vista.join(" "));
  $("#px-marcas").innerHTML = doc.marcas.map(m => pxForma(m, m.id === PX.sel)).join("");
  let h = "";
  if (sel && !PX.tool) h = sel.pts.map((p, i) => `<circle class="px-ponta" data-p="${i}" cx="${p[0]}" cy="${p[1]}" r="${2.6 * k}"/>`).join("");
  if (pe) {
    const t = pxTipo(pe), pts = pe.solto ? [...pe.pts, pe.solto] : pe.pts;
    h = t.gesto === "area" || t.gesto === "linha"
      ? `<polyline class="px-fio" stroke="${t.tela}" points="${pts.map(q => q.join(",")).join(" ")}"/>` + pe.pts.map((p, i) => `<circle class="px-ponta${i ? "" : " fecha"}" cx="${p[0]}" cy="${p[1]}" r="${(i ? 1.5 : 3) * k}"/>`).join("")
      : pts.length > 1 ? pxForma({ ...pe, pts, id: 0 }, true) : "";
  }
  $("#px-pontas").innerHTML = h;
  $("#px-svg").classList.toggle("mira", !!PX.tool);
  $("#bt-px-desfazer").disabled = !PX.passos.length; $("#bt-px-refazer").disabled = !PX.refaz.length;
  $("#bt-px-zoom").hidden = k > .999;
}

// ------------------------------------------------------------------ o mouse sobre a foto
const pxPos = ev => {
  const r = $("#px-svg").getBoundingClientRect(), [x, y, w, h] = PX.vista, c = v => Math.round(v * 10) / 10;
  return [c(x + (ev.clientX - r.left) / r.width * w), c(y + (ev.clientY - r.top) / r.height * h)];
};
const pxPrende = ([x, y]) => [Math.max(-4, Math.min(PX.d.grade[0] + 4, x)), Math.max(-4, Math.min(PX.d.grade[1] + 4, y))];
// mantém a seta e o raio entre o menor e o maior que o objeto pode ter
function pxMedida(t, a, b) {
  const d = pxDist(a, b) || 1, k = Math.max(t.min ?? 0, Math.min(t.max ?? 1e9, d)) / d;
  return [Math.round((a[0] + (b[0] - a[0]) * k) * 10) / 10, Math.round((a[1] + (b[1] - a[1]) * k) * 10) / 10];
}
// tira os pontos que quase não mudam o contorno (Douglas-Peucker): um traço à mão livre vira uns 20 a 60 pontos
function pxSimples(p, tol = .7) {
  if (p.length < 3) return p;
  const a = p[0], b = p[p.length - 1], L = pxDist(a, b);
  let pior = 0, i = 0;
  for (let k = 1; k < p.length - 1; k++) {
    const d = L < .01 ? pxDist(p[k], a) : Math.abs((b[0] - a[0]) * (a[1] - p[k][1]) - (a[0] - p[k][0]) * (b[1] - a[1])) / L;
    if (d > pior) { pior = d; i = k; }
  }
  return pior <= tol ? [a, b] : [...pxSimples(p.slice(0, i + 1), tol).slice(0, -1), ...pxSimples(p.slice(i), tol)];
}
const pxPadrao = tipo => Object.fromEntries(PX.d.tipos[tipo].campos.map(c => [c.k, guardado(`px-${tipo}-${c.k}`, c.padrao ?? null)]));
function pxFerramenta(k) {
  PX.tool = k; PX.pend = null;
  if (k) PX.sel = null;
  $$("#px-tools button").forEach(b => b.classList.toggle("ativo", (b.dataset.tool || null) === k));
  const t = k && PX.d.tipos[k];
  $("#px-dica").textContent = !t ? "Clique numa marca para escolher; arraste para mover, e os pontos para acertar. Clique duplo na borda cria um ponto, e num ponto tira ele; Del apaga a marca."
    : { area: "Contorne com cliques ou desenhando sem soltar. Para fechar: o primeiro ponto, clique duplo ou Enter.", linha: "Clique em cada ponto do caminho. Clique duplo ou Enter termina.",
      seta: "Arraste de um ponto ao outro.", raio: "Clique, ou arraste do meio até a borda.", ponto: "Clique onde vai." }[t.gesto] + (t.dica ? ` ${t.nome}: ${t.dica}.` : "");
  pxDesenhar(); pxPainel();
}
function pxNova(m) {
  pxPasso();
  const { solto, livre, ...x } = m;
  x.id = ++PX.id; x.pts = x.pts.map(pxPrende);
  if (pxTipo(x).gesto === "area") {        // quase na borda da foto é na borda: não sobra uma tirinha sem pintar
    const gruda = (v, max) => v < 3 ? -1 : v > max - 3 ? max + 1 : v;
    x.pts = x.pts.map(([a, b]) => [gruda(a, PX.d.grade[0]), gruda(b, PX.d.grade[1])]);
  }
  PX.doc.marcas.push(x); PX.pend = null;
  // áreas e linhas são uma de cada vez; os objetos, vários seguidos
  if (["area", "linha"].includes(pxTipo(x).gesto)) { pxFerramenta(null); PX.sel = x.id; }
  pxMudou();
}
function pxTerminar() {
  const pe = PX.pend;
  if (!pe) return;
  const area = pxTipo(pe).gesto === "area";
  pe.pts = pe.pts.filter((p, i) => !i || pxDist(p, pe.pts[i - 1]) > .6);
  if (area && pe.pts.length > 3 && pxDist(pe.pts[0], pe.pts[pe.pts.length - 1]) < 2) pe.pts.pop();
  if (pe.pts.length < (area ? 3 : 2)) { PX.pend = null; return pxDesenhar(); }
  pxNova(pe);
}
const pxSvg = $("#px-svg");
pxSvg.onpointerdown = ev => {
  if (!PX.doc || ev.button === 2) return;
  ev.preventDefault(); document.activeElement?.blur?.();
  pxSvg.setPointerCapture(ev.pointerId);
  const p = pxPos(ev), t = PX.tool && PX.d.tipos[PX.tool], k = PX.vista[2] / PX.d.grade[0];
  if (ev.button === 1) { PX.arrasta = { pan: [ev.clientX, ev.clientY], v: [...PX.vista] }; return; }
  // clique duplo contado aqui: o desenho é refeito entre um clique e outro, e o dblclick do navegador se perde
  const u = PX.ultimo, duplo = u && ev.timeStamp - u[0] < 400 && Math.hypot(ev.clientX - u[1], ev.clientY - u[2]) < 6;
  PX.ultimo = duplo ? null : [ev.timeStamp, ev.clientX, ev.clientY];
  if (duplo && PX.pend) return pxTerminar();
  if (duplo && !t && pxMarca(PX.sel)) return pxPonto(p, ev.target.closest(".px-ponta"));
  if (!t) {
    const ponta = ev.target.closest(".px-ponta"), g = ev.target.closest(".px-m");
    if (ponta) PX.arrasta = { ponta: +ponta.dataset.p, id: PX.sel };
    else if (g) { PX.sel = +g.dataset.id; PX.arrasta = { id: PX.sel, de: p, pts: pxCopia(pxMarca(PX.sel).pts) }; pxDesenhar(); pxPainel(); }
    else { PX.sel = null; PX.arrasta = { pan: [ev.clientX, ev.clientY], v: [...PX.vista] }; pxDesenhar(); pxPainel(); }
    return;
  }
  if (t.gesto === "ponto") return pxNova({ tipo: PX.tool, pts: [p], ...pxPadrao(PX.tool) });
  if (t.gesto === "seta" || t.gesto === "raio") { PX.pend = { tipo: PX.tool, pts: [pxPrende(p)], ...pxPadrao(PX.tool) }; PX.arrasta = { cria: 1 }; return; }
  if (!PX.pend) PX.pend = { tipo: PX.tool, pts: [], ...pxPadrao(PX.tool) };
  const pe = PX.pend;
  if (t.gesto === "area" && pe.pts.length > 2 && pxDist(p, pe.pts[0]) < 4.5 * k) return pxTerminar();
  if (!pe.pts.length || pxDist(p, pe.pts[pe.pts.length - 1]) > .8) pe.pts.push(p);
  PX.arrasta = { livre: 1, de: pe.pts.length - 1 };
  pxDesenhar();
};
pxSvg.onpointermove = ev => {
  if (!PX.doc) return;
  const a = PX.arrasta, p = pxPos(ev), pe = PX.pend;
  if (!a) { if (pe && pe.pts.length) { pe.solto = p; pxDesenhar(); } return; }
  if (a.pan) {
    const r = pxSvg.getBoundingClientRect(), [W, H] = PX.d.grade, [x, y, w, h] = a.v;
    PX.vista = [Math.max(0, Math.min(W - w, x - (ev.clientX - a.pan[0]) / r.width * w)), Math.max(0, Math.min(H - h, y - (ev.clientY - a.pan[1]) / r.height * h)), w, h];
  } else if (a.cria) pe.solto = pxTipo(pe).gesto === "raio" && pxDist(p, pe.pts[0]) < 1.5 ? null : pxMedida(pxTipo(pe), pe.pts[0], p);
  else if (a.livre) {
    if (pxDist(p, pe.pts[pe.pts.length - 1]) > 1.2) { pe.pts.push(p); pe.solto = null; a.mexeu = 1; }
  } else {
    const m = pxMarca(a.id);
    if (!m) return;
    if (!a.passo) { if (a.de && pxDist(a.de, p) < .8) return; pxPasso(); a.passo = 1; }
    if (a.ponta != null) {
      const t = pxTipo(m), outro = m.pts[1 - a.ponta];
      if (t.gesto === "raio" && a.ponta === 0) { const d = [p[0] - m.pts[0][0], p[1] - m.pts[0][1]]; m.pts = m.pts.map(q => [q[0] + d[0], q[1] + d[1]]); }
      else m.pts[a.ponta] = t.gesto === "seta" || t.gesto === "raio" ? pxMedida(t, outro, p) : pxPrende(p);
    } else m.pts = a.pts.map(q => [Math.round((q[0] + p[0] - a.de[0]) * 10) / 10, Math.round((q[1] + p[1] - a.de[1]) * 10) / 10]);
    PX.quadros = null; pxParar(); pxAmostra();
  }
  pxDesenhar();
};
pxSvg.onpointerup = pxSvg.onpointercancel = ev => {
  const a = PX.arrasta, pe = PX.pend;
  PX.arrasta = null;
  if (!a || !PX.doc) return;
  if (a.cria && pe) {
    const t = pxTipo(pe);
    if (ev.type === "pointercancel" || (!pe.solto && t.gesto === "seta")) { PX.pend = null; return pxDesenhar(); }
    return pxNova({ ...pe, pts: [pe.pts[0], pe.solto || [pe.pts[0][0] + t.raio, pe.pts[0][1]]] });
  }
  if (a.livre && a.mexeu && pe) {
    pe.pts = [...pe.pts.slice(0, a.de), ...pxSimples(pe.pts.slice(a.de))];
    const area = pxTipo(pe).gesto === "area";
    if (area && pe.pts.length > 4 && pxDist(pe.pts[0], pe.pts[pe.pts.length - 1]) < 7) return pxTerminar();   // desenhou a volta toda
    return pxDesenhar();
  }
  if (a.passo) pxMudou();
};
// clique duplo na marca escolhida: num ponto, tira o ponto; na borda, põe um no pedaço mais perto do clique
function pxPonto(p, ponta) {
  const m = pxMarca(PX.sel), area = pxTipo(m).gesto === "area";
  if (!area && pxTipo(m).gesto !== "linha") return;
  const n = m.pts.length, lados = area ? n : n - 1;
  if (ponta) {
    if (n <= (area ? 3 : 2)) return;
    pxPasso(); m.pts.splice(+ponta.dataset.p, 1); return pxMudou();
  }
  let melhor = [1e9, 0];
  for (let i = 0; i < lados; i++) {
    const a = m.pts[i], b = m.pts[(i + 1) % n], l = pxDist(a, b) ** 2 || 1;
    const k = Math.max(0, Math.min(1, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / l));
    const d = pxDist(p, [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k]);
    if (d < melhor[0]) melhor = [d, i + 1];
  }
  if (melhor[0] > 6) return;
  pxPasso(); m.pts.splice(melhor[1], 0, p); pxMudou();
}
pxSvg.oncontextmenu = ev => { ev.preventDefault(); if (PX.pend) pxTerminar(); };
pxSvg.addEventListener("wheel", ev => {
  if (!PX.doc) return;
  ev.preventDefault();
  const [W, H] = PX.d.grade, p = pxPos(ev), [x, y, w] = PX.vista, n = Math.max(W / 8, Math.min(W, w * (ev.deltaY > 0 ? 1.2 : 1 / 1.2))), k = n / w;
  PX.vista = [Math.max(0, Math.min(W - n, p[0] - (p[0] - x) * k)), Math.max(0, Math.min(H - n * H / W, p[1] - (p[1] - y) * k)), n, n * H / W];
  pxDesenhar();
}, { passive: false });
$("#bt-px-zoom").onclick = () => { PX.vista = [0, 0, ...PX.d.grade]; pxDesenhar(); };
document.addEventListener("keydown", ev => {
  if (!pxLigada() || ev.target.closest("input, select, textarea, dialog")) return;
  const k = ev.key.toLowerCase(), ctrl = ev.ctrlKey || ev.metaKey;
  const faz = f => { ev.preventDefault(); f(); };
  if (ctrl && k === "z" && !ev.shiftKey) {
    if (PX.pend) return faz(() => { PX.pend.pts.pop(); if (!PX.pend.pts.length) PX.pend = null; pxDesenhar(); });
    return faz(() => pxVoltar(PX.passos, PX.refaz));
  }
  if (ctrl && (k === "y" || k === "z")) return faz(() => pxVoltar(PX.refaz, PX.passos));
  if (ctrl) return;
  if (k === "enter" && PX.pend) return faz(pxTerminar);
  if (k === "escape") return faz(() => PX.pend ? (PX.pend = null, pxDesenhar()) : pxFerramenta(null));
  if (k === "backspace" && PX.pend) return faz(() => { PX.pend.pts.pop(); if (!PX.pend.pts.length) PX.pend = null; pxDesenhar(); });
  if ((k === "delete" || k === "backspace") && pxMarca(PX.sel)) return faz(pxApagarMarca);
  if (k === " ") return faz(pxTocar);
});
function pxApagarMarca() {
  pxPasso();
  PX.doc.marcas = PX.doc.marcas.filter(m => m.id !== PX.sel); PX.sel = null;
  pxMudou();
}

// ------------------------------------------------------------------ painel: campos da marca, ajustes da água e a lista
function pxCampos(box, campos, de, mudou) {
  box.innerHTML = campos.map((c, i) => c.tipo === "cor"
    ? `<label class="px-cor">${c.nome}<span><input type="color" data-i="${i}" value="#${de[c.k] || "f2f0ea"}"${de[c.k] ? "" : ' class="auto"'}>
       <button class="sec mini" data-auto="${i}"${de[c.k] ? "" : " disabled"}>${de[c.k] ? "voltar: " : ""}${c.vazia || "da foto"}</button></span></label>`
    : c.tipo === "faixa" ? `<label title="${esc(c.dica || "")}">${c.nome}<input type="range" data-i="${i}" min="${c.min}" max="${c.max}" step="${c.passo}" value="${de[c.k] ?? c.padrao}"></label>`
      : `<label>${c.nome}<select data-i="${i}">${c.opcoes.map(([v, t], j) => `<option value="${j}"${String(v) === String(de[c.k] ?? c.padrao) ? " selected" : ""}>${esc(t)}</option>`).join("")}</select></label>`).join("");
  $$("[data-i]", box).forEach(el => {
    const c = campos[+el.dataset.i];
    const valor = () => c.tipo === "cor" ? el.value.slice(1) : c.tipo === "faixa" ? +el.value : c.opcoes[+el.value][0];
    if (c.tipo !== "opcoes") el.oninput = () => mudou(c.k, valor(), false);
    el.onchange = () => { mudou(c.k, valor(), true); el.blur(); };
  });
  $$("[data-auto]", box).forEach(b => b.onclick = () => mudou(campos[+b.dataset.auto].k, null, true));
}
function pxPainel() {
  const doc = PX.doc, m = pxMarca(PX.sel), box = $("#px-props"), agua = doc.marcas.some(x => x.tipo === "mar");
  box.hidden = !m;
  if (m) {
    const t = pxTipo(m);
    $("#px-props-nome").textContent = t.nome;
    let guardou = false;
    pxCampos($("#px-campos"), t.campos, m, (k, v, fim) => {
      if (!guardou) { pxPasso(); guardou = true; }
      m[k] = v; if (["larg", "comp", "raio", "esteira"].includes(k)) guardar(`px-${m.tipo}-${k}`, v);   // o próximo sai do mesmo tamanho
      pxMudou(fim);
    });
  }
  $("#px-agua").hidden = !agua || (m && m.tipo !== "mar");
  if (agua) {
    let guardou = false;
    pxCampos($("#px-ajustes"), PX.d.ajustes, doc.ajustes, (k, v, fim) => {
      if (!guardou) { pxPasso(); guardou = true; }
      doc.ajustes[k] = v; pxMudou(fim);
    });
  }
  $("#px-lista-n").textContent = doc.marcas.length;
  $("#px-lista").innerHTML = [...doc.marcas].reverse().map(x => `<button data-id="${x.id}" class="${x.id === PX.sel ? "ativo" : ""}"><i style="background:${pxTipo(x).tela}"></i>${pxTipo(x).nome}</button>`).join("");
  $$("#px-lista button").forEach(b => {
    b.onclick = () => { const id = +b.dataset.id; pxFerramenta(null); PX.sel = id; pxDesenhar(); pxPainel(); };
    b.onmouseenter = b.onmouseleave = ev => $(`#px-marcas [data-id="${b.dataset.id}"]`)?.classList.toggle("viva", ev.type === "mouseenter" || +b.dataset.id === PX.sel);
  });
}
$("#bt-px-apagar").onclick = () => pxMarca(PX.sel) && pxApagarMarca();
// a ordem importa: o que foi marcado depois cobre o de antes
$("#bt-px-cima").onclick = () => pxOrdem(true);
$("#bt-px-baixo").onclick = () => pxOrdem(false);
function pxOrdem(cima) {
  const m = pxMarca(PX.sel);
  if (!m) return;
  pxPasso();
  PX.doc.marcas = PX.doc.marcas.filter(x => x !== m);
  PX.doc.marcas[cima ? "push" : "unshift"](m);
  pxMudou();
}

// ------------------------------------------------------------------ o resultado
async function pxPedir(n, quantos) {
  const { id, marcas, ajustes } = PX.doc;
  const r = await fetch("/api/pixel/amostra", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pasta: PX.pasta, id, marcas, ajustes, n, quantos }) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).erro || `erro ${r.status}`);
  return createImageBitmap(await r.blob());
}
const pxPinta = (im, linha = 0) => { const [W, H] = PX.d.grade; $("#px-tela").getContext("2d").drawImage(im, 0, linha * H, W, H, 0, 0, W, H); };
// vários toques seguidos viram um pedido só, e nunca há dois ao mesmo tempo: o próximo leva o estado mais novo
function pxAmostra(espera = 120) {
  clearTimeout(PX.tAmostra);
  PX.tAmostra = setTimeout(async () => {
    if (!PX.doc) return;
    if (PX.pedindo) { PX.denovo = true; return; }
    PX.pedindo = true;
    const doc = PX.doc;
    $("#px-estado").textContent = "desenhando…";
    try {
      const im = await pxPedir(PX.n, 1);
      if (PX.doc === doc && !PX.toca) { pxPinta(im); $("#px-estado").textContent = ""; }
    } catch (e) { if (PX.doc === doc) $("#px-estado").textContent = e.message; }
    PX.pedindo = false;
    if (PX.denovo) { PX.denovo = false; pxAmostra(0); }
  }, espera);
}
function pxParar() { PX.toca = 0; $("#bt-px-tocar").textContent = "▶ Ver em movimento"; }
const pxMomento = () => { $("#px-n").value = PX.n; $("#px-n-v").textContent = fmtS(PX.n / PX.d.fps); };
async function pxTocar() {
  if (PX.toca) { pxParar(); return pxAmostra(0); }
  const vez = PX.toca = Date.now(), doc = PX.doc, N = PX.d.quadros, LOTE = 12;
  $("#bt-px-tocar").textContent = "❚❚ Parar";
  const qs = PX.quadros ||= [];
  let t0 = 0, de = PX.n;
  const anda = agora => {
    if (PX.toca !== vez) return;
    const pronto = qs[Math.floor(PX.n / LOTE)];
    if (pronto) {
      if (!t0) { t0 = agora; de = PX.n; }
      pxPinta(pronto, PX.n % LOTE); pxMomento();
      const n = (de + Math.floor((agora - t0) / 1000 * PX.d.fps)) % N;
      if (qs[Math.floor(n / LOTE)]) PX.n = n; else { PX.n = Math.floor(n / LOTE) * LOTE; t0 = 0; }   // ainda não chegou: espera
    }
    requestAnimationFrame(anda);
  };
  requestAnimationFrame(anda);
  // a partir de onde está, dando a volta
  const lotes = N / LOTE, ini = Math.floor(PX.n / LOTE);
  try {
    for (let i = 0; i < lotes; i++) {
      const k = (ini + i) % lotes;
      if (qs[k]) continue;
      $("#px-estado").textContent = `desenhando o movimento… ${Math.round(i / lotes * 100)}%`;
      const im = await pxPedir(k * LOTE, LOTE);
      if (PX.toca !== vez || PX.doc !== doc || PX.quadros !== qs) return;
      qs[k] = im;
    }
    $("#px-estado").textContent = "";
  } catch (e) { if (PX.toca === vez) { pxParar(); $("#px-estado").textContent = e.message; } }
}
$("#bt-px-tocar").onclick = pxTocar;
$("#px-n").oninput = ev => { pxParar(); PX.n = +ev.target.value; pxMomento(); const q = PX.quadros?.[Math.floor(PX.n / 12)]; if (q) pxPinta(q, PX.n % 12); else pxAmostra(30); };

// ------------------------------------------------------------------ exportar
$("#px-gif").onchange = ev => guardar("px-gif", ev.target.checked);
$("#px-marca").onchange = ev => guardar("px-marca", ev.target.checked);
$("#bt-px-exportar").onclick = async () => {
  if (!PX.doc.marcas.length) return aviso("Marque pelo menos a água ou a mata antes de exportar.");
  await pxGuardarJa(); pxParar();
  rodar("pixel", { cena: PX.doc.id, marca: $("#px-marca").checked, gif: $("#px-gif").checked }, async () => {
    await carregarPixel();
    aviso("Pixel art pronta: está em Já exportados, logo abaixo.", "info", 5000);
  });
};
$("#bt-px-pasta").onclick = () => abrir("pixel");
function pxProntas() {
  const l = PX.doc?.prontas || [];
  $("#px-prontas-topo").hidden = !l.length;
  $("#px-prontas").innerHTML = l.map(f => `<div class="final"><video src="${arq(f.rel, f.mtime)}" controls loop muted preload="metadata" playsinline></video>
    <div class="info"><span><b>${esc(f.nome)}</b><br><span class="mudo">MP4${f.gif ? " e GIF" : ""}</span></span><span>
      <button class="sec mini" data-abrir="${esc(f.rel)}">ver na pasta</button></span></div></div>`).join("");
  $$("[data-abrir]", $("#px-prontas")).forEach(b => b.onclick = () => abrir(b.dataset.abrir));
}
