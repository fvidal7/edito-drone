// Edito Drone — interface local
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const enc = encodeURIComponent;

const guardado = (k, padrao) => { try { const v = localStorage.getItem(k); return v === null ? padrao : JSON.parse(v); } catch { return padrao; } };
const guardar = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} };

const E = {
  pasta: guardado("pasta", ""),
  voo: null,
  inicio: null,
  filtro: "todas",
  formato: guardado("formato", "reels"),
  cor: guardado("cor", { look: "natural", intensidade: 1, lut: "", lut_intensidade: 0.7 }),
  aposJob: null,
};

const NOMES = { triagem: "Triagem", cor: "Comparando cores", vertical: "Enquadramento 9:16",
  reels: "Gerando Reels", youtube: "Gerando vídeo do YouTube", takes: "Exportando takes" };

// ------------------------------------------------------------------ utilidades
async function api(url, corpo) {
  const r = await fetch(url, corpo === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.erro || `erro ${r.status}`);
  return j;
}
const arq = (rel, v = "") => `/arquivo?pasta=${enc(E.pasta)}&rel=${enc(rel)}&v=${v}`;
function aviso(msg, tipo = "erro", ms = 6000) {
  const a = $("#aviso"); a.textContent = msg; a.className = tipo === "info" ? "info" : "";
  clearTimeout(aviso.t); aviso.t = setTimeout(() => a.classList.add("oculto"), ms);
}
const fmtT = s => `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, "0")}`;
// mesmo critério de midia.nome_curto: número da DJI, senão número final do nome, senão o começo
const curto = a => {
  const dji = a.match(/_(\d{4})_[A-Z]?\./); if (dji) return dji[1];
  const stem = a.replace(/\.[^.]+$/, ""), fim = stem.match(/(\d+)$/);
  return fim ? "#" + fim[1] : stem.slice(0, 14);
};
function vazio(el, txt) { el.innerHTML = `<div class="vazio">${txt}</div>`; }

// ------------------------------------------------------------------ início
async function iniciar() {
  E.inicio = await api("/api/inicio");
  const sel = $("#sel-voo");
  for (const v of E.inicio.voos) {
    const o = new Option(`${v.nome} (${v.videos})${v.triado ? " ✓" : ""}`, v.pasta);
    sel.add(o);
  }
  $("#encoders").textContent = `vídeo: ${E.inicio.encoder_h264} / ${E.inicio.encoder_hevc}`;
  montarCor();
  montarFormato();
  if (E.pasta) await escolherVoo(E.pasta);
  const j = await api("/api/job");
  if (j.rodando) acompanhar(j);
}

async function escolherVoo(pasta) {
  E.pasta = pasta; guardar("pasta", pasta);
  const sel = $("#sel-voo");
  if (pasta && ![...sel.options].some(o => o.value === pasta)) sel.add(new Option(pasta.split("\\").pop(), pasta));
  sel.value = pasta;
  await carregarVoo();
}

async function carregarVoo() {
  if (!E.pasta) return;
  try { E.voo = await api(`/api/voo?pasta=${enc(E.pasta)}`); }
  catch (e) { aviso(e.message); E.voo = null; return; }
  const t = E.voo.triagem;
  $("#info-voo").innerHTML = `${E.voo.videos} vídeos · ${t ? `${t.resumo.cenas_selecionadas} cenas boas` : "não triado"}<br>`
    + `${E.voo.espaco_livre_gb} GB livres no disco`;
  aplicarProjeto(E.voo.projeto || {});
  renderTriagem(); renderCorRes(); renderFinais();
  if ($("#aba-vertical").classList.contains("ativa")) carregarVertical();
}

// ajustes guardados por voo em _saida/projeto.json (o título de um voo não vaza para outro)
const CAMPOS_VOO = ["titulo", "subtitulo", "musica", "inicio_musica"];
function aplicarProjeto(p) {
  for (const k of CAMPOS_VOO) {
    const padrao = k === "musica" ? guardado("m-musica", "") : "";  // a última música usada serve de sugestão
    $("#m-" + k).value = p[k] ?? padrao;
  }
  if (p.cor) { E.cor = { ...E.cor, ...p.cor }; sincronizarCor(); }
  analisarMusica();
}
let projetoT, projetoPend = {};
function salvarProjeto(ajustes) {
  if (!E.pasta) return;
  Object.assign(projetoPend, ajustes);
  clearTimeout(projetoT);
  const pasta = E.pasta;
  projetoT = setTimeout(async () => {
    const corpo = { pasta, ajustes: projetoPend }; projetoPend = {};
    try { const p = await api("/api/projeto", corpo); if (E.voo && E.pasta === pasta) E.voo.projeto = p; }
    catch (e) { aviso(e.message); }
  }, 400);
}

// ------------------------------------------------------------------ abas
$$("#passos button").forEach(b => b.onclick = () => {
  $$("#passos button").forEach(x => x.classList.toggle("ativo", x === b));
  $$(".aba").forEach(a => a.classList.toggle("ativa", a.id === "aba-" + b.dataset.aba));
  if (b.dataset.aba === "vertical") carregarVertical();
  if (b.dataset.aba === "finais") renderFinais();
});

$("#sel-voo").onchange = e => e.target.value && escolherVoo(e.target.value);
$("#bt-pasta").onclick = async () => {
  const r = await api("/api/escolher", { tipo: "pasta", inicial: E.pasta ? E.pasta + "\\x" : "" });
  if (r.caminho) escolherVoo(r.caminho);
};

function exigeVoo() {
  if (!E.pasta) { aviso("Escolha a pasta do voo primeiro."); return false; }
  return true;
}
function exigeTriagem() {
  if (!exigeVoo()) return false;
  if (!E.voo?.triagem) { aviso("Rode a triagem deste voo primeiro (passo 1)."); return false; }
  return true;
}

// ------------------------------------------------------------------ 1. triagem
function renderTriagem() {
  const g = $("#grade-triagem");
  const t = E.voo?.triagem;
  if (!t) { vazio(g, "Este voo ainda não foi triado. Clique em <b>Rodar triagem</b>."); $("#resumo-triagem").textContent = ""; return; }
  resumoTriagem(t.resumo);
  alertasTriagem(t.alertas || []);
  g.innerHTML = "";
  for (const c of t.cenas) {
    const d = document.createElement("div");
    d.className = "cena " + (c.selecionada ? "sel" : "desc");
    d.dataset.estado = c.selecionada ? "sel" : "desc";
    const corNota = c.nota >= 7 ? "var(--verde)" : c.nota >= 5 ? "#e6b43c" : "var(--vermelho)";
    d.innerHTML = `
      <div class="img" style="background-image:url('${c.miniatura ? arq("_saida/triagem/" + c.miniatura, t.gerado_em) : ""}')">
        <span class="tag">${c.orientacao === "vertical" ? "9:16" : "16:9"}</span>
        <span class="nota" style="color:${corNota}">${c.nota.toFixed(1)}</span>
        ${c.manobra ? `<span class="manobra" title="${dicaManobra(c)}">${c.manobra}</span>` : ""}
      </div>
      <div class="info"><b>${c.id}</b> <span class="mudo">${curto(c.arquivo)} · ${c.inicio.toFixed(1)}–${c.fim.toFixed(1)}s (${c.duracao.toFixed(1)}s)</span>
        <div class="estado">${c.selecionada ? "● usar" : "● fora" + (c.motivo ? ": " + c.motivo : "")}</div></div>`;
    d.onclick = async () => {
      const novo = !c.selecionada;
      try {
        const r = await api("/api/triagem/cena", { pasta: E.pasta, id: c.id, selecionada: novo });
        c.selecionada = novo; t.resumo = r;
        d.className = "cena " + (novo ? "sel" : "desc"); d.dataset.estado = novo ? "sel" : "desc";
        $(".estado", d).textContent = novo ? "● usar" : "● fora" + (c.motivo ? ": " + c.motivo : "");
        resumoTriagem(r); aplicarFiltro();
        $("#info-voo").innerHTML = `${E.voo.videos} vídeos · ${r.cenas_selecionadas} cenas boas<br>${E.voo.espaco_livre_gb} GB livres no disco`;
      } catch (e) { aviso(e.message); }
    };
    g.appendChild(d);
  }
  aplicarFiltro();
}
function dicaManobra(c) {
  const m = c.metricas || {};
  if (m.velocidade_m_s !== undefined)
    return `telemetria: ${m.velocidade_m_s} m/s · ${m.altura_m} m de altura · giro ${m.giro_graus_s}°/s · gimbal ${m.gimbal_graus}°`;
  return `pela imagem: ${m.velocidade_pct_s}%/s`;
}
function alertasTriagem(lista) {
  const box = $("#alertas-triagem");
  box.hidden = !lista.length;
  if (!lista.length) return;
  $("summary", box).textContent = `⚠ ${lista.length} alerta${lista.length > 1 ? "s" : ""} de captação`;
  const ul = $("ul", box);
  ul.innerHTML = "";
  for (const a of lista) { const li = document.createElement("li"); li.textContent = a; ul.appendChild(li); }
}
function resumoTriagem(r) {
  $("#resumo-triagem").textContent = `${r.cenas_selecionadas} selecionadas (${r.duracao_selecionada_s}s) · ${r.cenas_descartadas} fora`;
}
function aplicarFiltro() {
  $$("#grade-triagem .cena").forEach(d =>
    d.classList.toggle("oculto", E.filtro !== "todas" && d.dataset.estado !== E.filtro));
}
$$("#filtro-triagem button").forEach(b => b.onclick = () => {
  E.filtro = b.dataset.f;
  $$("#filtro-triagem button").forEach(x => x.classList.toggle("ativo", x === b));
  aplicarFiltro();
});
$("#bt-triagem").onclick = () => {
  if (!exigeVoo()) return;
  const o = {};
  for (const k of ["corte_inicio", "corte_fim", "dur_min", "tremor_max", "velocidade_max", "brilho_min", "manobra_min"]) {
    const v = $("#t-" + k).value; if (v !== "") o[k] = v;
  }
  o.corte_auto = $("#t-corte_auto").checked;
  o.manter_manuais = $("#t-manter_manuais").checked;
  o.limites_adaptativos = $("#t-limites_adaptativos").checked;
  rodar("triagem", o, carregarVoo);
};

// ------------------------------------------------------------------ 2. cor
function montarCor() {
  const box = $("#looks");
  const nomes = { neutro: "Sem look", natural: "Natural", quente: "Quente", dramatico: "Dramático" };
  for (const [k, desc] of Object.entries(E.inicio.looks)) {
    const b = document.createElement("button");
    b.dataset.look = k;
    b.innerHTML = `<b>${nomes[k] || k}</b><span>${desc}</span>`;
    b.onclick = () => { E.cor.look = k; salvarCor(); };
    box.appendChild(b);
  }
  const sel = $("#c-lut");
  for (const l of E.inicio.luts) sel.add(new Option(l.nome + (l.log ? "  (D-Log — não usar em perfil Normal)" : ""), l.nome));
  sincronizarCor();
  $("#c-intensidade").oninput = e => { E.cor.intensidade = +e.target.value; salvarCor(); };
  $("#c-lut").onchange = e => { E.cor.lut = e.target.value; salvarCor(); };
  $("#c-lut_intensidade").oninput = e => { E.cor.lut_intensidade = +e.target.value; salvarCor(); };
  atualizarCor();
}
function sincronizarCor() {
  $("#c-intensidade").value = E.cor.intensidade;
  $("#c-lut").value = E.cor.lut;
  $("#c-lut_intensidade").value = E.cor.lut_intensidade;
  atualizarCor();
}
function salvarCor() {
  guardar("cor", E.cor);
  salvarProjeto({ cor: { ...E.cor } });
  atualizarCor();
}
function atualizarCor() {
  $$("#looks button").forEach(b => b.classList.toggle("ativo", b.dataset.look === E.cor.look));
  $("#o-intensidade").textContent = (+E.cor.intensidade).toFixed(1);
  $("#o-lut").textContent = (+E.cor.lut_intensidade).toFixed(2);
  $("#c-lut_intensidade").disabled = !E.cor.lut;
  const look = E.cor.look === "neutro" ? "sem look" : `${E.cor.look} ${(+E.cor.intensidade).toFixed(1)}`;
  $("#resumo-cor").innerHTML = `<b>Cor dos vídeos</b><br>${look}${E.cor.lut ? `<br>LUT ${E.cor.lut} ${(+E.cor.lut_intensidade).toFixed(2)}` : ""}`;
}
function opcoesCor() {
  const o = {};
  if (E.cor.look !== "neutro" || E.cor.lut) { o.look = E.cor.look; o.intensidade = E.cor.intensidade; }
  if (E.cor.lut) { o.lut = E.cor.lut; o.lut_intensidade = E.cor.lut_intensidade; }
  return o;
}
$("#bt-comparar").onclick = () => {
  if (!exigeTriagem()) return;
  const o = {};
  if (E.cor.lut) { o.lut = E.cor.lut; o.lut_intensidade = E.cor.lut_intensidade; }
  rodar("cor", o, carregarVoo);
};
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
    ${vid ? `<div><div class="mudo">${vid.nome}</div><video class="v169" src="${arq(vid.rel, vid.mtime)}" controls loop muted></video></div>` : ""}
    ${img ? `<div><div class="mudo">${img.nome}</div><img src="${arq(img.rel, img.mtime)}"></div>` : ""}</div>`;
}

// ------------------------------------------------------------------ 3. recorte 9:16
const FRAC = (2160 * 9 / 16) / 3840;  // largura do recorte / largura do quadro
async function carregarVertical() {
  const g = $("#grade-vertical");
  if (!E.voo?.triagem) { vazio(g, "Rode a triagem primeiro."); return; }
  let d;
  try { d = await api(`/api/enquadramento?pasta=${enc(E.pasta)}`); } catch (e) { vazio(g, e.message); return; }
  $("#resumo-vertical").textContent = `${d.cenas.length} cenas horizontais · ${d.verticais} já verticais passam direto`
    + (d.tem_plano ? "" : " · ainda não calculado");
  g.innerHTML = "";
  if (!d.cenas.length) { vazio(g, "Nenhuma cena horizontal selecionada."); return; }
  for (const c of d.cenas) {
    const el = document.createElement("div");
    el.className = "cena vert sel";
    let x = c.x ?? 0.5;
    el.innerHTML = `
      <div class="quadro" style="background-image:url('${c.img ? arq(c.img) : ""}')"><div class="janela"></div>
        <span class="tag">${c.id}</span><span class="nota">${c.nota.toFixed(1)}</span></div>
      <div class="controles">
        <input type="range" min="${FRAC / 2}" max="${1 - FRAC / 2}" step="0.005" value="${x}">
        <div class="linha"><span class="mudo">${curto(c.arquivo)} · ${c.inicio.toFixed(1)}–${c.fim.toFixed(1)}s</span>
          <span class="modo"></span></div>
      </div>`;
    const jan = $(".janela", el), rng = $("input", el), modo = $(".modo", el), quadro = $(".quadro", el);
    const desenhar = () => { jan.style.left = `${(x - FRAC / 2) * 100}%`; jan.style.width = `${FRAC * 100}%`; };
    const rotulo = (manual) => {
      modo.innerHTML = manual ? `<span class="manual">manual</span> · <a href="#" class="auto">automático</a>`
        : `<span class="mudo">${c.modo ? "auto: " + c.modo + (c.pontos ? " (move)" : "") : "não calculado"}</span>`;
      const a = $(".auto", modo);
      if (a) a.onclick = async ev => {
        ev.preventDefault();
        await api("/api/enquadramento/cena", { pasta: E.pasta, id: c.id, automatico: true });
        aviso("Volta ao automático quando você clicar em Calcular enquadramento.", "info", 3500);
        c.modo = null; c.pontos = null;
        rotulo(false);
      };
    };
    const salvar = async () => {
      try { await api("/api/enquadramento/cena", { pasta: E.pasta, id: c.id, x }); rotulo(true); }
      catch (e) { aviso(e.message); }
    };
    rng.oninput = () => { x = +rng.value; desenhar(); };
    rng.onchange = salvar;
    let arrastando = false;
    const mover = ev => {
      const r = quadro.getBoundingClientRect();
      x = Math.min(1 - FRAC / 2, Math.max(FRAC / 2, (ev.clientX - r.left) / r.width));
      rng.value = x; desenhar();
    };
    quadro.onpointerdown = ev => { arrastando = true; quadro.setPointerCapture(ev.pointerId); mover(ev); };
    quadro.onpointermove = ev => arrastando && mover(ev);
    quadro.onpointerup = () => { if (arrastando) { arrastando = false; salvar(); } };
    desenhar(); rotulo(c.manual);
    g.appendChild(el);
  }
}
$("#bt-vertical").onclick = () => {
  if (!exigeTriagem()) return;
  rodar("vertical", { modo: $("#v-modo").value }, carregarVertical);
};

// ------------------------------------------------------------------ 4. gerar vídeo
const CFG_FMT = {
  reels: { min: 15, max: 60, dur: 20, pmin: 1.5, pmax: 3.5 },
  youtube: { min: 20, max: 240, dur: 60, pmin: 3, pmax: 6 },
  youtube1080: { min: 20, max: 240, dur: 60, pmin: 3, pmax: 6 },
};
function montarFormato() {
  $$("#formatos button").forEach(b => b.onclick = () => { E.formato = b.dataset.fmt; guardar("formato", E.formato); aplicarFormato(true); });
  for (const k of CAMPOS_VOO) {
    const el = $("#m-" + k);
    el.addEventListener("change", () => {
      if (k === "musica") guardar("m-musica", el.value);
      salvarProjeto({ [k]: el.value });
    });
  }
  $("#m-speed_ramp").checked = guardado("m-speed_ramp", false);
  $("#m-speed_ramp").onchange = e => guardar("m-speed_ramp", e.target.checked);
  $("#m-ordem").value = guardado("m-ordem", "musica");
  $("#m-ordem").onchange = e => guardar("m-ordem", e.target.value);
  $("#m-duracao").oninput = e => { $("#o-duracao").textContent = e.target.value; analisarMusica(); };
  $("#m-plano_min").oninput = () => ajustarPlanos("min");
  $("#m-plano_max").oninput = () => ajustarPlanos("max");
  $("#m-musica").addEventListener("change", analisarMusica);
  aplicarFormato(false);
  if ($("#m-musica").value) analisarMusica();
}
function aplicarFormato(reset) {
  const c = CFG_FMT[E.formato];
  $$("#formatos button").forEach(b => b.classList.toggle("ativo", b.dataset.fmt === E.formato));
  const d = $("#m-duracao"); d.min = c.min; d.max = c.max;
  if (reset || +d.value < c.min || +d.value > c.max) d.value = c.dur;
  $("#o-duracao").textContent = d.value;
  if (reset) { $("#m-plano_min").value = c.pmin; $("#m-plano_max").value = c.pmax; }
  ajustarPlanos();
  analisarMusica();
}
function ajustarPlanos(mexeu) {
  const a = $("#m-plano_min"), b = $("#m-plano_max");
  if (+a.value > +b.value) { if (mexeu === "min") b.value = a.value; else a.value = b.value; }
  $("#o-plano_min").textContent = (+a.value).toFixed(1);
  $("#o-plano_max").textContent = (+b.value).toFixed(1);
}
$("#bt-musica").onclick = async () => {
  const r = await api("/api/escolher", { tipo: "musica", inicial: $("#m-musica").value });
  if (r.caminho) { $("#m-musica").value = r.caminho; guardar("m-musica", r.caminho); salvarProjeto({ musica: r.caminho }); analisarMusica(); }
};
let analiseT;
function analisarMusica() {
  clearTimeout(analiseT);
  const cam = $("#m-musica").value.trim();
  if (!cam) { $("#m-info").textContent = ""; return; }
  analiseT = setTimeout(async () => {
    $("#m-info").textContent = "analisando a música…";
    try {
      const r = await api(`/api/musica?caminho=${enc(cam)}&duracao=${$("#m-duracao").value}`);
      $("#m-info").textContent = `${r.bpm} BPM · trecho sugerido ${fmtT(r.inicio)}–${fmtT(r.fim)} (${(r.fim - r.inicio).toFixed(1)}s) da música de ${fmtT(r.duracao)}`;
    } catch (e) { $("#m-info").textContent = e.message; }
  }, 500);
}
$("#bt-gerar").onclick = () => gerar(false);
$("#bt-gerar-outra").onclick = () => gerar(true);
function gerar(outra) {
  if (!exigeTriagem()) return;
  const musica = $("#m-musica").value.trim();
  if (!musica) { aviso("Escolha a música."); return; }
  const o = { ...opcoesCor(), musica, duracao: $("#m-duracao").value,
    plano_min: $("#m-plano_min").value, plano_max: $("#m-plano_max").value, versao: outra ? "nova" : "",
    titulo: $("#m-titulo").value.trim(), subtitulo: $("#m-subtitulo").value.trim(),
    speed_ramp: $("#m-speed_ramp").checked, sem_fade: $("#m-sem_fade").checked, ordem: $("#m-ordem").value,
    normalizar: $("#m-normalizar").checked };
  const ini = $("#m-inicio_musica").value; if (ini !== "") o.inicio_musica = ini;
  if (E.formato !== "reels") o.resolucao = E.formato === "youtube1080" ? "1080" : "4k";
  $("#res-montar").innerHTML = "";
  rodar(E.formato === "reels" ? "reels" : "youtube", o, async () => {
    await carregarVoo();
    const f = E.voo.finais[0];
    if (f) $("#res-montar").innerHTML = blocoFinal(f, true);
    ligarBotoesFinais($("#res-montar"));
  });
}

// ------------------------------------------------------------------ 5. takes
$("#bt-takes").onclick = () => {
  if (!exigeTriagem()) return;
  rodar("takes", { ...opcoesCor(), formato: $("#k-formato").value, uhd: $("#k-uhd").checked,
    normalizar: $("#k-normalizar").checked });
};
$("#bt-abrir-takes").onclick = () => abrir("_saida/takes");

// ------------------------------------------------------------------ vídeos prontos
function blocoFinal(f, grande = false) {
  const vert = f.nome.includes("_reels");
  return `<div class="final" ${grande ? `style="max-width:${vert ? 420 : 960}px"` : ""}>
    <video src="${arq(f.rel, f.mtime)}" ${f.capa ? `poster="${arq(f.capa, f.mtime)}"` : ""} controls preload="metadata"></video>
    <div class="info"><span><b>${f.nome}</b><br><span class="mudo">${f.mb} MB</span></span>
      <button class="sec mini" data-abrir="${f.rel}">mostrar na pasta</button></div></div>`;
}
function ligarBotoesFinais(el) { $$("[data-abrir]", el).forEach(b => b.onclick = () => abrir(b.dataset.abrir)); }
function renderFinais() {
  const box = $("#lista-finais");
  const fs = E.voo?.finais || [];
  if (!fs.length) { vazio(box, "Nenhum vídeo gerado ainda. Vá em <b>Gerar vídeo</b>."); return; }
  box.innerHTML = fs.map(f => blocoFinal(f)).join("");
  ligarBotoesFinais(box);
}
$("#bt-abrir-final").onclick = () => abrir("_saida/final");
async function abrir(rel) {
  if (!exigeVoo()) return;
  try { await api("/api/abrir", { pasta: E.pasta, rel }); } catch (e) { aviso("Ainda não existe: " + rel); }
}

// ------------------------------------------------------------------ tarefas
async function rodar(comando, opcoes, depois) {
  try {
    const j = await api("/api/job", { comando, pasta: E.pasta, opcoes });
    E.aposJob = depois || null;
    acompanhar(j);
  } catch (e) { aviso(e.message); }
}
let poll;
function acompanhar(j) {
  const t = $("#tarefa");
  t.classList.remove("oculto", "ok", "falhou");
  $$("button.pri").forEach(b => b.disabled = true);
  clearInterval(poll);
  const atualizar = j => {
    $("#tarefa-titulo").textContent = NOMES[j.comando] || j.comando;
    const barra = $("#tarefa-barra");
    if (j.progresso == null && j.rodando) barra.classList.add("indef");
    else { barra.classList.remove("indef"); barra.style.width = `${Math.round((j.progresso ?? (j.codigo === 0 ? 1 : 0)) * 100)}%`; }
    const fim = j.rodando ? Date.now() / 1000 : j.fim;
    $("#tarefa-tempo").textContent = `${Math.round(fim - j.inicio)}s`;
    const log = $("#tarefa-log"); const noFim = log.scrollTop + log.clientHeight >= log.scrollHeight - 5;
    log.textContent = j.log.join("\n"); if (noFim) log.scrollTop = log.scrollHeight;
    if (!j.rodando && j.codigo !== null) {
      clearInterval(poll);
      $$("button.pri").forEach(b => b.disabled = false);
      $("#bt-cancelar").classList.add("oculto");
      if (j.codigo === 0) {
        t.classList.add("ok"); $("#tarefa-titulo").textContent += " — pronto";
        const f = E.aposJob; E.aposJob = null; if (f) f();
        setTimeout(() => { if (!t.classList.contains("falhou") && $("#tarefa-log").classList.contains("oculto")) t.classList.add("oculto"); }, 6000);
      } else if (j.cancelado) {
        $("#tarefa-titulo").textContent += " — cancelado"; E.aposJob = null;
      } else {
        t.classList.add("falhou"); $("#tarefa-titulo").textContent += " — falhou";
        const erro = j.log.filter(l => l.startsWith("erro") || l.includes("Error")).slice(-2).join("\n") || j.log.slice(-3).join("\n");
        aviso(erro || "a tarefa falhou — veja o log", "erro", 12000);
      }
    }
  };
  $("#bt-cancelar").classList.remove("oculto");
  atualizar(j);
  poll = setInterval(async () => { try { atualizar(await api("/api/job")); } catch {} }, 800);
}
$("#bt-log").onclick = () => $("#tarefa-log").classList.toggle("oculto");
$("#bt-cancelar").onclick = () => api("/api/job/cancelar", {});

iniciar().catch(e => aviso(e.message));
