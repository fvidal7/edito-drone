// Edito Drone — aba Cor (Etapa 7): galeria de looks e LUTs em quadros do voo, e o criador de looks.
//
// O servidor manda os quadros (sem look) e, para cada look, a tabela de cor 25³ feita pela conta do render
// (/api/cor/tabela; no criador, /api/cor/receita). Aqui a tabela é aplicada aos pixels: trocar de cena não pede
// tabela nova, e mexer num controle do criador pede uma só. As receitas estão em dronetools/looks.py.
// Usa de app.js: $, $$, E, api, enc, esc, aviso, pv, salvarProjeto, exigeTriagem, rodar, carregarVoo, arq, COR_PADRAO.

const COR = {
  quadros: null, q: 0, pixels: new Map(), tabelas: new Map(), fila: [], pedindo: 0, imagens: [], abrindo: 0, editando: null, original: false,
  cor: "azul", arrasto: -1e9,
};
const COR_N = 25;
const lookDe = nome => (E.inicio?.looks || []).find(l => l.nome === nome && !l.erro);
const TITULOS_GRUPO = [["meu", "Meus looks", ""], ["suave", "Suaves", "para o dia a dia"],
  ["exagerado", "Exagerados", "cores fortes de propósito; se passar do ponto, baixe a intensidade"]];

// a cor gravada no voo pode citar um look ou uma LUT que não existe mais
function corQueExiste(c, avisar = false) {
  if (lookDe(c.look)) return c;
  if (avisar) aviso(`O look “${c.look}” deste voo não existe mais: a cor voltou para o Natural.`, "info", 8000);
  return { ...c, look: COR_PADRAO.look, intensidade: 1 };
}

// ------------------------------------------------------------------ tabela de cor aplicada aos pixels
// interpolação tetraédrica, a mesma do lut3d do render
function corAplicar(origem, tab, vinheta) {
  const { width: w, height: h, data: a } = origem, sai = new ImageData(w, h), b = sai.data, n = COR_N;
  if (!tab) { b.set(a); return sai; }
  const passo = (n - 1) / 255, dg = n * 3, db = n * n * 3;
  const cx = w / 2, cy = h / 2, meia = Math.hypot(cx, cy);
  for (let y = 0, i = 0; y < h; y++) for (let x = 0; x < w; x++, i += 4) {
    const r = a[i] * passo, g = a[i + 1] * passo, bl = a[i + 2] * passo;
    const r0 = Math.min(r | 0, n - 2), g0 = Math.min(g | 0, n - 2), b0 = Math.min(bl | 0, n - 2);
    const fr = r - r0, fg = g - g0, fb = bl - b0;
    const p0 = b0 * db + g0 * dg + r0 * 3, p3 = p0 + db + dg + 3;
    let p1, p2, f1, f2, f3;
    if (fr > fg) {
      if (fg > fb) { p1 = p0 + 3; p2 = p1 + dg; f1 = fr; f2 = fg; f3 = fb; }
      else if (fr > fb) { p1 = p0 + 3; p2 = p1 + db; f1 = fr; f2 = fb; f3 = fg; }
      else { p1 = p0 + db; p2 = p1 + 3; f1 = fb; f2 = fr; f3 = fg; }
    } else if (fb > fg) { p1 = p0 + db; p2 = p1 + dg; f1 = fb; f2 = fg; f3 = fr; }
    else if (fb > fr) { p1 = p0 + dg; p2 = p1 + db; f1 = fg; f2 = fb; f3 = fr; }
    else { p1 = p0 + dg; p2 = p1 + 3; f1 = fg; f2 = fr; f3 = fb; }
    const k0 = 1 - f1, k1 = f1 - f2, k2 = f2 - f3;
    // ffmpeg vignette: cos(ângulo * d)^4, d = distância ao centro / meia diagonal
    let v = 1;
    if (vinheta) { v = Math.cos(vinheta * Math.hypot(x - cx, y - cy) / meia); v *= v; v *= v; }
    b[i] = (tab[p0] * k0 + tab[p1] * k1 + tab[p2] * k2 + tab[p3] * f3) * v + 0.5;
    b[i + 1] = (tab[p0 + 1] * k0 + tab[p1 + 1] * k1 + tab[p2 + 1] * k2 + tab[p3 + 1] * f3) * v + 0.5;
    b[i + 2] = (tab[p0 + 2] * k0 + tab[p1 + 2] * k1 + tab[p2 + 2] * k2 + tab[p3 + 2] * f3) * v + 0.5;
    b[i + 3] = 255;
  }
  return sai;
}
function corPintar(cv, img, t) {
  const tab = t?.tab || null;
  if (cv.feito?.img === img && cv.feito.tab === tab) return;   // chamada a cada tabela que chega: só repinta o que mudou
  cv.feito = { img, tab };
  if (cv.width !== img.width || cv.height !== img.height) { cv.width = img.width; cv.height = img.height; }
  cv.getContext("2d").putImageData(corAplicar(img, tab, t?.vinheta || 0), 0, 0);
}

async function corLerTabela(r) {
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).erro || `erro ${r.status}`);
  const tab = new Uint8Array(await r.arrayBuffer());
  if (tab.length !== COR_N ** 3 * 3) throw new Error("tabela de cor com tamanho errado");
  return { tab, vinheta: +r.headers.get("X-Vinheta") || 0 };
}
// parâmetros de um look (com ou sem LUT) para o servidor; "neutro" sem LUT não precisa de tabela
function corParametros(c) {
  const o = {};
  if (c.look !== "neutro" || c.lut) { o.look = c.look; o.intensidade = c.intensidade; }
  if (c.lut) { o.lut = c.lut; o.lut_intensidade = c.lut_intensidade; }
  return o;
}
const corChave = c => JSON.stringify([corParametros(c), lookDe(c.look)?.v]);
// a tabela pronta, ou null enquanto não chega (corDesenhar é chamado quando chegar)
function corTabela(c, frente = false) {
  if (!Object.keys(corParametros(c)).length) return { tab: null, vinheta: 0 };
  const k = corChave(c), t = COR.tabelas.get(k);
  if (t?.tab) return t;
  if (t && !(t.falhou < performance.now() - 5000)) return null;   // pedida, ou falhou agora há pouco
  COR.tabelas.set(k, {});
  COR.fila[frente ? "unshift" : "push"]({ k, url: "/api/cor/tabela?" + new URLSearchParams(corParametros(c)) });
  corFila();
  return null;
}
async function corFila() {
  if (COR.pedindo >= 4 || !COR.fila.length || COR.editando) return;   // no criador, os controles vêm primeiro
  const { k, url } = COR.fila.shift();
  COR.pedindo++;
  corFila();
  try {
    const t = await corLerTabela(await fetch(url));
    COR.tabelas.delete(k); COR.tabelas.set(k, t);
    while (COR.tabelas.size > 400) COR.tabelas.delete(COR.tabelas.keys().next().value);
    corDesenhar();
  } catch (e) {
    COR.tabelas.set(k, { falhou: performance.now() });
    if (k === corChave(E.cor)) aviso(e.message);
  } finally { COR.pedindo--; corFila(); }
}

// ------------------------------------------------------------------ quadros do voo
function corVooNovo() {
  if (COR.voo === E.pasta && COR.triado === !!E.voo?.triagem) return;
  Object.assign(COR, { voo: E.pasta, triado: !!E.voo?.triagem, quadros: null, q: 0 });
  COR.pixels.clear();
  COR.imagens = [];
}
async function abrirCor() {
  carregarPerfil();
  if (!E.pasta) { corMensagem("Escolha a pasta do voo primeiro."); return; }
  if (COR.quadros) { corDesenhar(); return; }
  corMensagem("abrindo os quadros do voo…");
  const pasta = E.pasta;
  try {
    const r = await api(`/api/cor/quadros?pasta=${enc(pasta)}`);
    if (E.pasta !== pasta) return;
    COR.quadros = r.quadros;
  } catch (e) { corMensagem(e.message); return; }
  if (!COR.quadros.length) { corMensagem("Este voo não tem nenhum vídeo para mostrar."); return; }
  corCenas();
  corDesenhar();
}
function corMensagem(txt) { const m = $("#cor-msg"); m.hidden = !txt; m.textContent = txt || ""; }
// {grande, mini, tira} do quadro q como ImageData, ou null enquanto abre (corDesenhar é chamado quando abrir)
function corPixels(q) {
  const p = COR.pixels.get(q);
  if (p) return p.grande ? p : null;
  const pasta = E.pasta, item = COR.quadros[q], novo = {}, im = new Image();
  COR.pixels.set(q, novo);
  im.onload = () => {
    if (E.pasta !== pasta || COR.pixels.get(q) !== novo) return;
    const w = im.naturalWidth, h = im.naturalHeight, emPe = h > w;
    // recorta do meio para a proporção pedida e reduz
    const pegar = (lw, lh) => {
      const cv = document.createElement("canvas"); cv.width = lw; cv.height = lh;
      const c = cv.getContext("2d", { willReadFrequently: true }), k = Math.max(lw / w, lh / h);
      c.imageSmoothingQuality = "high";
      c.drawImage(im, (lw - w * k) / 2, (lh - h * k) / 2, w * k, h * k);
      return c.getImageData(0, 0, lw, lh);
    };
    COR.pixels.set(q, { grande: pegar(w, h), mini: emPe ? pegar(180, 225) : pegar(240, 150), tira: emPe ? pegar(72, 90) : pegar(120, 75) });
    corDesenhar();
  };
  im.onerror = () => { novo.falhou = true; corDesenhar(); };   // não insiste
  // cada quadro sai de um take 4K (~1 s): dois por vez, o que está na tela primeiro, para não segurar as tabelas
  COR.imagens[q === COR.q ? "unshift" : "push"](() => { im.src = `/api/cor/quadro?${new URLSearchParams({ pasta, arquivo: item.arquivo, t: item.t })}`; });
  const acabou = () => { COR.abrindo--; corImagens(); };
  im.addEventListener("load", acabou); im.addEventListener("error", acabou);
  corImagens();
  return null;
}
function corImagens() {
  while (COR.abrindo < 2 && COR.imagens.length) { COR.abrindo++; COR.imagens.shift()(); }
}

// ------------------------------------------------------------------ desenhar: quadro grande, outras cenas, galeria
// a cor que está valendo na tela: a do voo ou a do look que está sendo criado
const corAtual = () => COR.editando ? COR.editando.tabela : corTabela(E.cor, true);
function corDesenhar() {
  if (!COR.quadros?.length || !$("#aba-cor").classList.contains("ativa")) return;
  cancelAnimationFrame(COR.raf);
  COR.raf = requestAnimationFrame(() => {
    const t = corAtual(), p = corPixels(COR.q);
    if (p) {
      corMensagem("");
      if (t || COR.original) corPintar($("#cor-canvas"), p.grande, COR.original ? null : t);
    } else corMensagem(COR.pixels.get(COR.q).falhou ? "Não consegui abrir este quadro. Escolha outra cena abaixo." : "abrindo o quadro…");
    $("#cor-selo").hidden = !COR.original;
    COR.quadros.forEach((_, i) => {
      const x = corPixels(i), cv = $(`#cor-cenas [data-q="${i}"] canvas`);
      if (x && t && cv) corPintar(cv, x.tira, t);
    });
    corMiniaturas();
  });
}
function corCenas() {
  const box = $("#cor-cenas");
  box.innerHTML = "";
  COR.quadros.forEach((q, i) => {
    const b = document.createElement("button");
    b.dataset.q = i; b.title = `${q.cena ? q.cena + " · " : ""}take ${q.curto}`;
    b.setAttribute("aria-label", "Ver o look na cena " + b.title);
    b.appendChild(document.createElement("canvas"));
    b.onclick = () => { COR.q = i; corMarcarCena(); corDesenhar(); };
    box.appendChild(b);
  });
  corMarcarCena();
}
const corMarcarCena = () => $$("#cor-cenas button").forEach((b, i) => b.classList.toggle("ativo", i === COR.q));

function montarCor() {
  const box = $("#cor-galeria");
  box.innerHTML = "";
  const grupo = (titulo, nota) => {
    const s = document.createElement("section");
    s.innerHTML = `<h2>${esc(titulo)}${nota ? ` <small>${esc(nota)}</small>` : ""}</h2><div class="look-grade"></div>`;
    box.appendChild(s);
    return $(".look-grade", s);
  };
  const cartao = (onde, dados, titulo, desc, clique) => {
    const b = document.createElement("button");
    b.className = "look"; Object.assign(b.dataset, dados); b.title = desc;
    b.innerHTML = `<canvas width="180" height="225"></canvas><b>${esc(titulo)}</b><small>${esc(desc)}</small>`;
    b.onclick = clique;
    onde.appendChild(b);
  };
  for (const [g, titulo, nota] of TITULOS_GRUPO) {
    const lista = E.inicio.looks.filter(l => l.grupo === g);
    if (!lista.length) continue;
    const onde = grupo(titulo, nota);
    for (const l of lista) {
      if (l.erro) { onde.insertAdjacentHTML("beforeend", `<div class="look ruim">⚠ ${esc(l.nome)}.json: ${esc(l.erro)}</div>`); continue; }
      cartao(onde, { look: l.nome }, l.titulo, l.descricao, () => {
        if (E.cor.look !== l.nome) Object.assign(E.cor, { look: l.nome, intensidade: 1, lut: "" });  // como na miniatura
        sincronizarCor(); salvarCor();
      });
    }
  }
  const luts = E.inicio.luts.filter(l => !l.log);
  if (luts.length) {
    const onde = grupo("LUTs da sua pasta", "somam com o look escolhido; clique de novo para tirar");
    for (const l of luts) cartao(onde, { lut: l.nome }, l.nome, "LUT .cube", () => {
      E.cor.lut = E.cor.lut === l.nome ? "" : l.nome;
      sincronizarCor(); salvarCor();
    });
  }
  sincronizarCor();
}
function corMiniaturas() {
  if (COR.editando) return;
  clearTimeout(COR.depois);
  // arrastando um controle: as das LUTs mudam a cada passo, então esperam a mão parar
  if (performance.now() < COR.arrasto + 300) { COR.depois = setTimeout(corMiniaturas, 320); return; }
  const p = COR.pixels.get(COR.q)?.mini;
  if (!p) return;
  $$("#cor-galeria .look[data-look], #cor-galeria .look[data-lut]").forEach(b => {
    const c = b.dataset.look ? { look: b.dataset.look, intensidade: 1, lut: "" } : { ...E.cor, lut: b.dataset.lut };
    const marca = COR.q + corChave(c) + COR.voo;
    if (b.dataset.feita === marca) return;
    const t = corTabela(c);
    if (t) { corPintar($("canvas", b), p, t); b.dataset.feita = marca; }
  });
}

function sincronizarCor() {
  $("#c-intensidade").value = E.cor.intensidade;
  $("#c-lut_intensidade").value = E.cor.lut_intensidade;
  atualizarCor();
}
function salvarCor() {
  salvarProjeto({ cor: { ...E.cor } });
  atualizarCor();
  pv("pvAtualizar", { atraso: 250 });   // o look e a LUT aparecem na hora na prévia
}
function atualizarCor() {
  $$("#cor-galeria .look[data-look]").forEach(b => b.classList.toggle("ativo", b.dataset.look === E.cor.look));
  $$("#cor-galeria .look[data-lut]").forEach(b => b.classList.toggle("ativo", b.dataset.lut === E.cor.lut));
  $$("#cor-galeria .look[data-look], #cor-galeria .look[data-lut]").forEach(b => b.setAttribute("aria-pressed", b.classList.contains("ativo")));
  $("#o-intensidade").textContent = (+E.cor.intensidade).toFixed(1);
  $("#o-lut").textContent = (+E.cor.lut_intensidade).toFixed(2);
  $("#l-lut").hidden = !E.cor.lut;
  const l = lookDe(E.cor.look), titulo = l?.titulo || E.cor.look, sem = E.cor.look === "neutro";
  $("#c-intensidade").disabled = sem;
  if (!COR.editando) $("#cor-nome").textContent = titulo + (E.cor.lut ? ` + LUT ${E.cor.lut}` : "");
  $("#bt-look-novo").textContent = sem ? "Criar um look do zero" : "Criar um look a partir deste";
  $("#bt-look-editar").hidden = $("#bt-look-apagar").hidden = l?.grupo !== "meu";
  $("#bt-look-cube").disabled = sem;
  pv("mostrarEstilo");
  $("#resumo-cor").innerHTML = `<b>Cor dos vídeos</b><br>${esc(sem ? "sem look" : `${titulo} ${(+E.cor.intensidade).toFixed(1)}`)}${E.cor.lut ? `<br>LUT ${esc(E.cor.lut)} ${(+E.cor.lut_intensidade).toFixed(2)}` : ""}`;
  corDesenhar();
}
$("#c-intensidade").oninput = e => { COR.arrasto = performance.now(); E.cor.intensidade = +e.target.value; salvarCor(); };
$("#c-lut_intensidade").oninput = e => { COR.arrasto = performance.now(); E.cor.lut_intensidade = +e.target.value; salvarCor(); };

// segurar o botão ou a imagem mostra o original; no criador, um toque rápido na imagem escolhe a cor daquele ponto
function corOriginal(sim) { if (COR.original !== sim) { COR.original = sim; corDesenhar(); } }
for (const [el, espera] of [[$("#bt-ver-original"), 0], [$("#cor-tela"), 180]]) {
  let t, x = null;
  el.addEventListener("pointerdown", ev => {
    if (ev.button) return;
    x = [ev.clientX, ev.clientY]; clearTimeout(t);
    if (espera) t = setTimeout(() => corOriginal(true), espera); else corOriginal(true);
  });
  const soltar = ev => {
    clearTimeout(t);
    if (x && espera && !COR.original && ev.type === "pointerup" && COR.editando) corPegar(ev);
    x = null; corOriginal(false);
  };
  for (const e of ["pointerup", "pointerleave", "pointercancel"]) el.addEventListener(e, soltar);
}
$("#bt-ver-original").addEventListener("keydown", ev => { if ([" ", "Enter"].includes(ev.key)) { ev.preventDefault(); corOriginal(true); } });
$("#bt-ver-original").addEventListener("keyup", () => corOriginal(false));

// ------------------------------------------------------------------ criador de looks
// [chave, rótulo, mínimo, fundo do trilho, dica]
const LK_LUZ = [["exposicao", "Exposição", -100], ["contraste", "Contraste", -100],
  ["altas", "Partes claras", -100, "", "céu, nuvens e areia"], ["sombras", "Sombras", -100, "", "mata fechada e contraluz"],
  ["pretos", "Pretos", -100, "", "para a direita, desbota como filme; para a esquerda, afunda"],
  ["vinheta", "Escurecer as bordas", 0]];
const LK_COR = [["temperatura", "Temperatura", -100, "#3b82f6,#8a8a92,#f59e0b"], ["matiz", "Verde ↔ magenta", -100, "#22a55a,#8a8a92,#d946ef"],
  ["saturacao", "Saturação", -100, "#6b6b73,#c0504a"],
  ["vibracao", "Vibração", -100, "#6b6b73,#e0705f", "aumenta mais as cores fracas e poupa as que já estão fortes"]];
const LK_CORES = { vermelho: 0, laranja: 28, amarelo: 52, verde: 110, ciano: 180, azul: 215, roxo: 275, magenta: 320 };
const LK_ARCO = "#f33,#fa3,#ee3,#3d3,#3dd,#46f,#c4f,#f3a,#f33";
const lkGraus = v => Math.sign(v) * 180 * (Math.abs(v) / 100) ** 1.5;   // looks.graus_matiz

function lkAjuste(onde, rotulo, valor, { min = -100, max = 100, fundo = "", dica = "", unidade = "" }, mudou) {
  const l = document.createElement("label");
  l.className = "ajuste"; l.title = [dica, unidade ? "" : "dois cliques voltam para zero"].filter(Boolean).join("; ");
  l.innerHTML = `<span>${esc(rotulo)} <output></output></span><input type="range" min="${min}" max="${max}" step="1">`;
  const i = $("input", l), o = $("output", l);
  if (fundo) { i.classList.add("trilho"); i.style.setProperty("--trilho", `linear-gradient(90deg,${fundo})`); }
  const por = v => { i.value = v; o.textContent = (min < 0 && v > 0 ? "+" : "") + v + unidade; l.classList.toggle("mexido", !unidade && !!+v); };
  por(valor);
  i.oninput = () => { por(+i.value); mudou(+i.value); };
  if (!unidade) l.ondblclick = ev => { ev.preventDefault(); por(0); mudou(0); };
  onde.appendChild(l);
  return por;
}
function lkMontar() {
  const box = $("#lk-ajustes"), r = COR.editando.receita;
  box.innerHTML = "";
  const secao = (titulo, nota = "") => {
    const s = document.createElement("section");
    s.innerHTML = `<h2>${titulo}${nota ? ` <small>${nota}</small>` : ""}</h2><div class="lk-campos"></div>`;
    box.appendChild(s);
    return $(".lk-campos", s);
  };
  const simples = (onde, lista) => lista.forEach(([k, rotulo, min, fundo, dica]) =>
    lkAjuste(onde, rotulo, r[k] || 0, { min, fundo, dica }, v => { r[k] = v; lkMudou(); }));
  simples(secao("Luz"), LK_LUZ);
  simples(secao("Cor geral"), LK_COR);

  const cada = secao("Uma cor de cada vez", "clique na imagem para escolher a cor daquele ponto");
  const chips = document.createElement("div");
  chips.className = "lk-chips";
  cada.before(chips);
  const mexida = c => Object.values(r.cores?.[c] || {}).some(v => v);
  COR.mostrarCor = c => {
    COR.cor = c;
    chips.innerHTML = ""; cada.innerHTML = "";
    for (const [nome, h] of Object.entries(LK_CORES)) {
      const b = document.createElement("button");
      b.style.setProperty("--cor", `hsl(${h} 85% 52%)`); b.title = nome; b.setAttribute("aria-label", nome);
      b.className = (nome === c ? "ativo" : "") + (mexida(nome) ? " mexida" : "");
      b.setAttribute("aria-pressed", nome === c);
      b.onclick = () => COR.mostrarCor(nome);
      chips.appendChild(b);
    }
    chips.insertAdjacentHTML("beforeend", `<b>${c}</b>`);
    const h = LK_CORES[c], tom = (d, s = 80, l = 52) => `hsl(${(h + d + 360) % 360} ${s}% ${l}%)`;
    const giros = [-100, -75, -50, -25, 0, 25, 50, 75, 100].map(v => tom(lkGraus(v))).join(",");
    for (const [k, rotulo, fundo, dica] of [["matiz", "Virar para", giros, "que cor ela vira"],
      ["saturacao", "Força", `${tom(0, 5)},${tom(0, 95)}`, ""], ["luz", "Brilho", `${tom(0, 70, 15)},${tom(0, 80, 78)}`, ""]])
      lkAjuste(cada, rotulo, r.cores?.[c]?.[k] || 0, { fundo, dica }, v => {
        ((r.cores ||= {})[c] ||= {})[k] = v;
        $(`.lk-chips button[title="${c}"]`).classList.toggle("mexida", mexida(c));
        lkMudou();
      });
  };
  COR.mostrarCor(COR.cor);

  const tons = secao("Tingir", "uma cor por cima das sombras e outra das partes claras");
  for (const [k, nome] of [["tom_sombras", "Sombras"], ["tom_altas", "Partes claras"]]) {
    const por = (chave, v) => { (r[k] ||= { matiz: k === "tom_sombras" ? 210 : 35, forca: 0 })[chave] = v; lkMudou(); };
    lkAjuste(tons, nome + ": cor", r[k]?.matiz ?? (k === "tom_sombras" ? 210 : 35), { min: 0, max: 360, fundo: LK_ARCO, unidade: "°" }, v => por("matiz", v));
    lkAjuste(tons, nome + ": força", r[k]?.forca || 0, { min: 0 }, v => por("forca", v));
  }
}
// a tabela do look em edição; só a resposta do último pedido vale
let lkT = null, lkIndo = false;
function lkMudou() {
  COR.editando.mexeu = true;
  if (lkIndo) { lkT = true; return; }   // já há um pedido: outro sai quando ele voltar
  lkPedir();
}
async function lkPedir() {
  const ed = COR.editando;
  if (!ed) return;
  lkIndo = true; lkT = null;
  try {
    const t = await corLerTabela(await fetch("/api/cor/receita", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ receita: ed.receita }) }));
    if (COR.editando === ed) { ed.tabela = t; corDesenhar(); }
  } catch (e) { aviso(e.message); }
  finally { lkIndo = false; if (lkT) lkPedir(); }
}
// clique na imagem: a cor de CORES mais perto do matiz do original naquele ponto
function corPegar(ev) {
  const g = COR.pixels.get(COR.q)?.grande, r = $("#cor-canvas").getBoundingClientRect();
  if (!g) return;
  const x = Math.floor((ev.clientX - r.left) / r.width * g.width), y = Math.floor((ev.clientY - r.top) / r.height * g.height);
  if (x < 0 || y < 0 || x >= g.width || y >= g.height) return;
  const s = [0, 0, 0];
  for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) {
    const i = (Math.min(g.height - 1, Math.max(0, y + dy)) * g.width + Math.min(g.width - 1, Math.max(0, x + dx))) * 4;
    for (let k = 0; k < 3; k++) s[k] += g.data[i + k] / 81;
  }
  const mx = Math.max(...s), d = mx - Math.min(...s);
  if (d < 10) { aviso("Esse ponto é quase cinza: não tem uma cor para ajustar. Use Luz ou Tingir.", "info", 3500); return; }
  const h = 60 * (mx === s[0] ? ((s[1] - s[2]) / d + 6) % 6 : mx === s[1] ? (s[2] - s[0]) / d + 2 : (s[0] - s[1]) / d + 4);
  const dist = c => Math.abs((h - c + 540) % 360 - 180);
  COR.mostrarCor(Object.entries(LK_CORES).sort((a, b) => dist(a[1]) - dist(b[1]))[0][0]);
}

function lkAbrir(l, meu) {
  const usados = new Set(E.inicio.looks.map(x => x.titulo.toLowerCase()));
  let titulo = l.titulo;
  if (!meu) {
    const base = l.nome === "neutro" ? "Meu look" : `${l.titulo} meu`;
    titulo = base;
    for (let i = 2; usados.has(titulo.toLowerCase()); i++) titulo = `${base} ${i}`;
  }
  COR.editando = { receita: structuredClone(l.receita || {}), substituir: meu ? l.nome : null, tabela: corTabela({ look: l.nome, intensidade: 1, lut: "" }), mexeu: false };
  $("#lk-titulo").value = titulo;
  corModo();
  lkMontar();
  lkPedir();
}
function corModo() {
  const ed = !!COR.editando;
  $("#cor-criador").hidden = !ed; $("#cor-escolha").hidden = ed; $("#cor-forca").hidden = ed;
  if (ed) $("#cor-nome").textContent = COR.editando.substituir ? "Editando" : "Look novo"; else atualizarCor();
}
function lkFechar() { COR.editando = null; corModo(); corFila(); }
$("#bt-look-novo").onclick = () => lkAbrir(lookDe(E.cor.look), false);
$("#bt-look-editar").onclick = () => lkAbrir(lookDe(E.cor.look), true);
$("#lk-cancelar").onclick = () => { if (!COR.editando.mexeu || confirm("Sair sem salvar este look?")) lkFechar(); };
$("#lk-zerar").onclick = () => { COR.editando.receita = {}; lkMontar(); lkMudou(); };
$("#lk-titulo").onkeydown = ev => { if (ev.key === "Enter") $("#lk-salvar").click(); };
$("#lk-salvar").onclick = async () => {
  const ed = COR.editando, b = $("#lk-salvar");
  b.disabled = true;
  try {
    const r = await api("/api/cor/look", { titulo: $("#lk-titulo").value, receita: ed.receita, substituir: ed.substituir });
    E.inicio.looks = r.looks;
    Object.assign(E.cor, { look: r.nome, intensidade: 1, lut: "" });   // como estava na tela
    COR.editando = null;
    montarCor(); corModo(); salvarCor(); corFila();
    $(`#cor-galeria .look[data-look="${r.nome}"]`)?.scrollIntoView({ block: "nearest" });
    aviso("Look salvo. Ele já está valendo neste voo e aparece em todos os outros.", "info", 4000);
  } catch (e) { aviso(e.message); }
  finally { b.disabled = false; }
};
$("#bt-look-apagar").onclick = async () => {
  const l = lookDe(E.cor.look);
  if (!confirm(`Apagar o look “${l.titulo}”? Não dá para desfazer. Os vídeos prontos continuam iguais; voos e estilos que usam este look voltam para o Natural.`)) return;
  try {
    const r = await api("/api/cor/look/apagar", { nome: l.nome });
    E.inicio.looks = r.looks; E.inicio.estilos = r.estilos;
    Object.assign(E.cor, { look: COR_PADRAO.look, intensidade: 1 });
    montarCor(); salvarCor();
  } catch (e) { aviso(e.message); }
};
$("#bt-look-cube").onclick = () => {
  const l = lookDe(E.cor.look), a = document.createElement("a");
  a.href = "/api/cor/look/cube?" + new URLSearchParams({ nome: l.nome, intensidade: E.cor.intensidade });
  a.download = ""; document.body.appendChild(a); a.click(); a.remove();
  aviso(`${l.titulo}.cube foi para os Downloads.` + (l.receita.vinheta
    ? " O escurecimento das bordas não vai junto: uma LUT só guarda cor." : ""), "info", 6000);
};

// ------------------------------------------------------------------ perfil de cor do voo e clipe antes/depois
// Normal / D-Log M / HLG: detectado por take; dá para forçar no voo
async function carregarPerfil() {
  const info = $("#c-perfil-info");
  if (!E.pasta) { info.textContent = ""; return; }
  info.textContent = "conferindo os takes…";
  try {
    const r = await api(`/api/perfil?pasta=${enc(E.pasta)}`);
    E.perfil = r;
    const det = Object.entries(r.detectado).map(([k, n]) => `${n} ${r.nomes[k] || k}`).join(", ") || "nenhum take";
    const usaLog = r.forcado ? r.forcado === "dlogm" : !!r.detectado.dlogm;
    info.innerHTML = `detectado: ${esc(det)}`
      + (usaLog ? (r.lut_dlogm ? ` · LUT D-Log M: ${esc(r.lut_dlogm.split("\\").pop())}`
        : ` · <span class="alerta">falta a LUT oficial D-Log M → Rec.709 (Configurações)</span>`) : "")
      + ((r.forcado || r.detectado.dlogm || r.detectado.hlg) ? " · a conversão vem antes do look" : "");
  } catch (e) { info.textContent = e.message; }
}
$("#c-perfil").onchange = e => {
  salvarProjeto({ perfil_cor: e.target.value });
  aviso("Perfil de cor do voo mudado. Rode a triagem de novo para as notas e miniaturas usarem a imagem convertida "
    + "(os takes que mudaram são reanalisados; suas escolhas ficam).", "info", 8000);
  setTimeout(() => { COR.voo = null; corVooNovo(); abrirCor(); }, 600);
};
const opcoesCor = () => corParametros(E.cor);
$("#bt-antes-depois").onclick = () => {
  if (!exigeTriagem()) return;
  const c = opcoesCor();
  rodar("cor", { looks: c.look || "neutro", intensidade: c.intensidade, lut: c.lut, lut_intensidade: c.lut_intensidade,
    antes_depois: true }, carregarVoo);
};
function renderCorRes() {
  const box = $("#res-cor");
  const lista = E.voo?.cor || [];
  const img = lista.find(f => f.nome.endsWith(".jpg"));
  const vid = lista.find(f => f.nome.endsWith(".mp4"));
  if (!img && !vid) { box.innerHTML = ""; return; }
  box.innerHTML = `<div class="resultado">
    ${vid ? `<div><div class="mudo">${esc(vid.nome)}</div><video class="v169" src="${arq(vid.rel, vid.mtime)}" controls loop muted></video></div>` : ""}
    ${img ? `<div><div class="mudo">${esc(img.nome)}</div><img src="${arq(img.rel, img.mtime)}"></div>` : ""}</div>`;
}
