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
  ordem: guardado("t-ordem", "voo"),
  formato: guardado("formato", "reels"),
  cor: guardado("cor", { look: "natural", intensidade: 1, lut: "", lut_intensidade: 0.7 }),
  sb: null,        // storyboard (rascunho do plano) do formato atual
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
const fmtS = s => `${(+s).toFixed(1).replace(".", ",")} s`;
// mesmo critério de midia.nome_curto: número da DJI, senão número final do nome, senão o começo
const curto = a => {
  const dji = a.match(/_(\d{4})_[A-Z]?\./); if (dji) return dji[1];
  const stem = a.replace(/\.[^.]+$/, ""), fim = stem.match(/(\d+)$/);
  return fim ? "#" + fim[1] : stem.slice(0, 14);
};
const stem = a => a.replace(/\.[^.]+$/, "");
const esc = t => String(t ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function vazio(el, txt) { el.innerHTML = `<div class="vazio">${txt}</div>`; }

// miniatura em cache (1 por segundo) mais perto do instante t de um arquivo
function miniatura(arquivo, t) {
  const lista = E.voo?.miniaturas?.[arquivo];
  if (!lista || !lista.length) return null;
  let lo = 0, hi = lista.length - 1;
  while (lo < hi) { const m = (lo + hi) >> 1; if (lista[m] < t) lo = m + 1; else hi = m; }
  const k = lo > 0 && Math.abs(lista[lo - 1] - t) <= Math.abs(lista[lo] - t) ? lo - 1 : lo;
  return arq(`_saida/triagem/cache/${stem(arquivo)}/${String(lista[k]).padStart(4, "0")}.jpg`);
}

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
  $("#t-ordem").value = E.ordem;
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
  infoVoo();
  aplicarProjeto(E.voo.projeto || {});
  renderTriagem(); renderCorRes(); renderFinais();
  carregarStoryboard();
  if ($("#aba-vertical").classList.contains("ativa")) carregarVertical();
}
function infoVoo() {
  const t = E.voo?.triagem;
  $("#info-voo").innerHTML = `${E.voo.videos} vídeos · ${t ? `${t.resumo.cenas_selecionadas} cenas boas` : "não triado"}`
    + (t?.resumo?.estrelas ? ` · ${t.resumo.estrelas} ★` : "") + `<br>${E.voo.espaco_livre_gb} GB livres no disco`;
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
  if (b.dataset.aba === "montar") carregarStoryboard();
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
function cenasOrdenadas() {
  const cs = [...(E.voo?.triagem?.cenas || [])];
  if (E.ordem === "nota") cs.sort((a, b) => b.nota - a.nota);
  else if (E.ordem === "manobra") cs.sort((a, b) => (a.manobra || "~").localeCompare(b.manobra || "~") || b.nota - a.nota);
  return cs;
}
function renderTriagem() {
  const g = $("#grade-triagem");
  const t = E.voo?.triagem;
  if (!t) { vazio(g, "Este voo ainda não foi triado. Clique em <b>Rodar triagem</b>."); $("#resumo-triagem").textContent = ""; return; }
  resumoTriagem(t.resumo);
  alertasTriagem(t.alertas || []);
  g.innerHTML = "";
  for (const c of cenasOrdenadas()) g.appendChild(cartaoCena(c));
  aplicarFiltro();
}
function estadoCena(c) {
  if (c.nunca) return "desc nunca";
  return c.selecionada ? "sel" : "desc";
}
function textoEstado(c) {
  if (c.nunca) return "⛔ nunca usar";
  if (c.selecionada) return "● usar" + (c.estrela ? " · ★ obrigatória" : "");
  return "● fora" + (c.motivo ? ": " + c.motivo : "");
}
function cartaoCena(c) {
  const t = E.voo.triagem;
  const d = document.createElement("div");
  d.dataset.id = c.id;
  const corNota = c.nota >= 7 ? "var(--verde)" : c.nota >= 5 ? "#e6b43c" : "var(--vermelho)";
  const fundo = c.miniatura ? arq("_saida/triagem/" + c.miniatura, t.gerado_em) : "";
  d.innerHTML = `
    <div class="img" style="background-image:url('${fundo}')">
      <span class="tag">${c.orientacao === "vertical" ? "9:16" : "16:9"}</span>
      <span class="nota" style="color:${corNota}">${c.nota.toFixed(1)}</span>
      ${c.manobra ? `<span class="manobra" title="${esc(dicaManobra(c))}">${esc(c.manobra)}</span>` : ""}
      <span class="acoes">
        <button class="ic estrela" title="★ obrigatória nos vídeos">${c.estrela ? "★" : "☆"}</button>
        <button class="ic play" title="abrir o player: ver o trecho e ajustar início/fim">▶</button>
      </span>
      <span class="scrub"></span>
    </div>
    <div class="info"><b>${c.id}</b>${c.manual ? ' <span class="manual" title="escolhida ou ajustada à mão">✎</span>' : ""}
      <span class="mudo">${curto(c.arquivo)} · ${c.inicio.toFixed(1)}–${c.fim.toFixed(1)}s (${c.duracao.toFixed(1)}s)</span>
      <div class="estado"></div></div>`;
  const atualizar = () => {
    d.className = "cena " + estadoCena(c) + (c.estrela ? " estrela" : "");
    d.dataset.estado = c.selecionada ? "sel" : "desc";
    $(".estado", d).textContent = textoEstado(c);
    $(".ic.estrela", d).textContent = c.estrela ? "★" : "☆";
  };
  d.atualizar = atualizar;
  atualizar();
  d.onclick = () => editarCena(c, { selecionada: !c.selecionada });
  $(".ic.estrela", d).onclick = ev => { ev.stopPropagation(); editarCena(c, { estrela: !c.estrela }); };
  $(".ic.play", d).onclick = ev => { ev.stopPropagation(); abrirEditor(c); };
  // scrub: passar o mouse percorre o trecho pelas miniaturas em cache
  const img = $(".img", d), barra = $(".scrub", img);
  img.onmousemove = ev => {
    const r = img.getBoundingClientRect();
    const f = Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width));
    const u = miniatura(c.arquivo, c.inicio + f * (c.fim - c.inicio));
    if (u) img.style.backgroundImage = `url('${u}')`;
    barra.style.width = `${f * 100}%`;
  };
  img.onmouseleave = () => { img.style.backgroundImage = `url('${fundo}')`; barra.style.width = "0"; };
  return d;
}
// aplica uma edição (incluir/tirar, ★, ⛔, início/fim) e atualiza a tela
async function editarCena(c, mudancas) {
  try {
    const r = await api("/api/triagem/cena", { pasta: E.pasta, id: c.id, ...mudancas });
    Object.assign(c, r.cena);
    E.voo.triagem.resumo = r.resumo;
    if (r.cenas) {  // trecho mudou: pode ter surgido a cena "cortado à mão" ou sumido uma vizinha
      E.voo.triagem.cenas = r.cenas.map(x => x.id === c.id ? Object.assign(c, x) : x);
      renderTriagem();
    } else {
      $(`#grade-triagem .cena[data-id="${c.id}"]`)?.atualizar();
    }
    resumoTriagem(r.resumo); aplicarFiltro(); infoVoo();
    if (ED.cena === c) atualizarEditor();
    return true;
  } catch (e) { aviso(e.message); return false; }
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
  $("#resumo-triagem").textContent = `${r.cenas_selecionadas} selecionadas (${r.duracao_selecionada_s}s) · ${r.cenas_descartadas} fora`
    + (r.estrelas ? ` · ${r.estrelas} ★` : "");
}
function aplicarFiltro() {
  const porId = Object.fromEntries((E.voo?.triagem?.cenas || []).map(c => [c.id, c]));
  $$("#grade-triagem .cena").forEach(d => {
    const c = porId[d.dataset.id];
    const ok = E.filtro === "todas" || (E.filtro === "estrela" ? c?.estrela : d.dataset.estado === E.filtro);
    d.classList.toggle("oculto", !ok);
  });
}
$$("#filtro-triagem button").forEach(b => b.onclick = () => {
  E.filtro = b.dataset.f;
  $$("#filtro-triagem button").forEach(x => x.classList.toggle("ativo", x === b));
  aplicarFiltro();
});
$("#t-ordem").onchange = e => { E.ordem = e.target.value; guardar("t-ordem", E.ordem); renderTriagem(); };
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

// ------------------------------------------------------------------ player/editor de cena
const ED = { cena: null, dur: 0, ini: 0, fim: 0, tocando: false };
const video = $("#ed-video");
async function abrirEditor(c) {
  ED.cena = c;
  const a = (E.voo.triagem.arquivos || []).find(x => x.arquivo === c.arquivo);
  ED.dur = a?.duracao || c.fim + 1;
  ED.ini = c.inicio; ED.fim = c.fim;
  $("#editor").showModal();
  atualizarEditor();
  video.removeAttribute("src"); video.load();
  $("#ed-carregando").classList.remove("oculto");
  $("#ed-carregando").textContent = "preparando o player (só na primeira vez deste take)…";
  const arquivo = c.arquivo;
  try {
    const r = await api("/api/proxy", { pasta: E.pasta, arquivo });
    if (ED.cena?.arquivo !== arquivo) return;  // mudou de cena enquanto preparava
    video.src = arq(r.rel, r.mtime);
    video.onloadedmetadata = () => { video.currentTime = ED.ini; $("#ed-carregando").classList.add("oculto"); };
  } catch (e) { $("#ed-carregando").textContent = e.message; }
}
function atualizarEditor() {
  const c = ED.cena; if (!c) return;
  $("#ed-titulo").textContent = c.id + (c.estrela ? " ★" : "");
  $("#ed-sub").textContent = `${c.arquivo} · nota ${c.nota.toFixed(1)}${c.manobra ? " · " + c.manobra : ""}`;
  $("#ed-ini").value = ED.ini.toFixed(2); $("#ed-fim").value = ED.fim.toFixed(2);
  $("#ed-sel").textContent = c.selecionada ? "Tirar do vídeo" : "Incluir no vídeo";
  $("#ed-estrela").classList.toggle("ativo", !!c.estrela);
  $("#ed-nunca").classList.toggle("ativo", !!c.nunca);
  const comp = c.metricas?.componentes || {};
  $("#ed-info").textContent = `${textoEstado(c)} · ` + Object.entries(comp).map(([k, v]) => `${k} ${(+v).toFixed(2)}`).join(" · ");
  // linha do tempo do take: as outras cenas do mesmo arquivo em cinza, esta em destaque
  const L = $("#ed-outras"); L.innerHTML = "";
  for (const o of E.voo.triagem.cenas.filter(x => x.arquivo === c.arquivo && x !== c)) {
    const s = document.createElement("span");
    s.className = o.selecionada ? "sel" : "";
    s.style.left = `${o.inicio / ED.dur * 100}%`; s.style.width = `${(o.fim - o.inicio) / ED.dur * 100}%`;
    s.title = `${o.id} ${o.inicio.toFixed(1)}–${o.fim.toFixed(1)}s`;
    L.appendChild(s);
  }
  desenharFaixa();
}
function desenharFaixa() {
  const f = $("#ed-faixa");
  f.style.left = `${ED.ini / ED.dur * 100}%`; f.style.width = `${Math.max(0, ED.fim - ED.ini) / ED.dur * 100}%`;
  const editado = Math.abs(ED.ini - ED.cena.inicio) > 0.01 || Math.abs(ED.fim - ED.cena.fim) > 0.01;
  $("#ed-salvar").disabled = !editado;
  $("#ed-tempo").textContent = `${fmtT(video.currentTime || 0)} · trecho ${fmtS(ED.fim - ED.ini)}`;
}
video.ontimeupdate = () => {
  $("#ed-cursor").style.left = `${video.currentTime / ED.dur * 100}%`;
  if (ED.tocando && video.currentTime >= ED.fim) video.currentTime = ED.ini;  // toca o trecho em loop
  desenharFaixa();
};
$("#ed-play").onclick = () => {
  if (ED.tocando) { video.pause(); ED.tocando = false; $("#ed-play").textContent = "▶ tocar o trecho"; return; }
  if (video.currentTime < ED.ini || video.currentTime >= ED.fim - 0.05) video.currentTime = ED.ini;
  video.play().catch(() => {}); ED.tocando = true; $("#ed-play").textContent = "❚❚ pausar";
};
$("#ed-linha").onclick = ev => {
  const r = $("#ed-linha").getBoundingClientRect();
  video.currentTime = Math.max(0, Math.min(ED.dur, (ev.clientX - r.left) / r.width * ED.dur));
};
$("#ed-marca-ini").onclick = () => { ED.ini = Math.min(+video.currentTime.toFixed(2), ED.fim - 0.5); $("#ed-ini").value = ED.ini.toFixed(2); desenharFaixa(); };
$("#ed-marca-fim").onclick = () => { ED.fim = Math.max(+video.currentTime.toFixed(2), ED.ini + 0.5); $("#ed-fim").value = ED.fim.toFixed(2); desenharFaixa(); };
$("#ed-ini").onchange = e => { ED.ini = Math.max(0, +e.target.value); video.currentTime = ED.ini; desenharFaixa(); };
$("#ed-fim").onchange = e => { ED.fim = Math.min(ED.dur, +e.target.value); desenharFaixa(); };
$("#ed-salvar").onclick = async () => {
  if (await editarCena(ED.cena, { inicio: ED.ini, fim: ED.fim })) {
    ED.ini = ED.cena.inicio; ED.fim = ED.cena.fim; atualizarEditor();
    aviso("Trecho salvo — fica assim mesmo se a triagem rodar de novo.", "info", 3500);
  }
};
$("#ed-sel").onclick = () => editarCena(ED.cena, { selecionada: !ED.cena.selecionada });
$("#ed-estrela").onclick = () => editarCena(ED.cena, { estrela: !ED.cena.estrela });
$("#ed-nunca").onclick = () => editarCena(ED.cena, { nunca: !ED.cena.nunca });
function vizinha(passo) {
  const lista = cenasOrdenadas().filter(c => !$(`#grade-triagem .cena[data-id="${c.id}"]`)?.classList.contains("oculto"));
  const k = lista.indexOf(lista.find(c => c.id === ED.cena.id));
  const prox = lista[k + passo];
  if (prox) { ED.tocando = false; $("#ed-play").textContent = "▶ tocar o trecho"; abrirEditor(prox); }
}
$("#ed-ant").onclick = () => vizinha(-1);
$("#ed-prox").onclick = () => vizinha(1);
$("#ed-fechar").onclick = () => $("#editor").close();
$("#editor").addEventListener("close", () => {
  video.pause(); ED.tocando = false; $("#ed-play").textContent = "▶ tocar o trecho";
  if (!$("#editor").open) ED.cena = null;  // o evento chega depois: não apagar se já reabriu
});
$("#editor").addEventListener("keydown", ev => {
  if (ev.target.tagName === "INPUT") return;
  if (ev.key === "ArrowLeft") { ev.preventDefault(); vizinha(-1); }
  if (ev.key === "ArrowRight") { ev.preventDefault(); vizinha(1); }
  if (ev.key === " ") { ev.preventDefault(); $("#ed-play").click(); }
});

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
  $("#resumo-cor").innerHTML = `<b>Cor dos vídeos</b><br>${look}${E.cor.lut ? `<br>LUT ${esc(E.cor.lut)} ${(+E.cor.lut_intensidade).toFixed(2)}` : ""}`;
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
    ${vid ? `<div><div class="mudo">${esc(vid.nome)}</div><video class="v169" src="${arq(vid.rel, vid.mtime)}" controls loop muted></video></div>` : ""}
    ${img ? `<div><div class="mudo">${esc(img.nome)}</div><img src="${arq(img.rel, img.mtime)}"></div>` : ""}</div>`;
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
      marcarDesatualizado();
    });
  }
  $("#m-speed_ramp").checked = guardado("m-speed_ramp", false);
  $("#m-speed_ramp").onchange = e => { guardar("m-speed_ramp", e.target.checked); marcarDesatualizado(); };
  $("#m-normalizar").onchange = marcarDesatualizado;
  $("#m-ordem").value = guardado("m-ordem", "musica");
  $("#m-ordem").onchange = e => { guardar("m-ordem", e.target.value); marcarDesatualizado(); };
  $("#m-duracao").oninput = e => { $("#o-duracao").textContent = e.target.value; analisarMusica(); marcarDesatualizado(); };
  $("#m-plano_min").oninput = () => { ajustarPlanos("min"); marcarDesatualizado(); };
  $("#m-plano_max").oninput = () => { ajustarPlanos("max"); marcarDesatualizado(); };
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
  if (reset) carregarStoryboard();
}
function ajustarPlanos(mexeu) {
  const a = $("#m-plano_min"), b = $("#m-plano_max");
  if (+a.value > +b.value) { if (mexeu === "min") b.value = a.value; else a.value = b.value; }
  $("#o-plano_min").textContent = (+a.value).toFixed(1);
  $("#o-plano_max").textContent = (+b.value).toFixed(1);
}
$("#bt-musica").onclick = async () => {
  const r = await api("/api/escolher", { tipo: "musica", inicial: $("#m-musica").value });
  if (r.caminho) { $("#m-musica").value = r.caminho; guardar("m-musica", r.caminho); salvarProjeto({ musica: r.caminho }); analisarMusica(); marcarDesatualizado(); }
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
function opcoesPlano() {
  const o = { musica: $("#m-musica").value.trim(), duracao: $("#m-duracao").value,
    plano_min: $("#m-plano_min").value, plano_max: $("#m-plano_max").value, ordem: $("#m-ordem").value,
    speed_ramp: $("#m-speed_ramp").checked, normalizar: $("#m-normalizar").checked };
  const ini = $("#m-inicio_musica").value; if (ini !== "") o.inicio_musica = ini;
  return o;
}
function opcoesRender() {
  const o = { ...opcoesCor(), titulo: $("#m-titulo").value.trim(), subtitulo: $("#m-subtitulo").value.trim(),
    sem_fade: $("#m-sem_fade").checked, do_storyboard: true };
  if (E.formato !== "reels") o.resolucao = E.formato === "youtube1080" ? "1080" : "4k";
  return o;
}
const comandoFormato = () => E.formato === "reels" ? "reels" : "youtube";

// o storyboard foi montado com outras opções (música, duração, planos…)?
function desatualizado() {
  const p = E.sb?.plano; if (!p) return false;
  const o = opcoesPlano(), ped = p.pedido || {};
  const iniPed = ped.inicio_musica ?? null, iniAgora = o.inicio_musica !== undefined ? +o.inicio_musica : null;
  return p.musica !== o.musica || Math.abs((ped.duracao ?? p.duracao) - +o.duracao) > 0.01
    || Math.abs(p.plano_min - +o.plano_min) > 0.01 || Math.abs(p.plano_max - +o.plano_max) > 0.01
    || p.ordem_takes !== o.ordem || ((p.opcoes?.rampa ?? 1) > 1) !== o.speed_ramp
    || (p.opcoes?.normalizar ?? true) !== o.normalizar || iniPed !== iniAgora;
}
function marcarDesatualizado() { if (E.sb?.plano) renderStoryboard(); }

// ------------------------------------------------------------------ storyboard
async function carregarStoryboard() {
  if (!E.pasta || !E.voo?.triagem) { E.sb = null; renderStoryboard(); return; }
  try { E.sb = await api(`/api/plano?pasta=${enc(E.pasta)}&formato=${E.formato}`); }
  catch (e) { E.sb = null; aviso(e.message); }
  renderStoryboard();
}
const ocupado = { v: false };
async function editarPlano(corpo, msg) {
  if (ocupado.v) return;
  ocupado.v = true; $("#storyboard").classList.add("ocupado");
  try {
    E.sb = await api("/api/plano/editar", { pasta: E.pasta, formato: E.formato, ...corpo });
    renderStoryboard();
    if (msg) aviso(msg, "info", 3000);
  } catch (e) { aviso(e.message); }
  finally { ocupado.v = false; $("#storyboard").classList.remove("ocupado"); }
}
async function montarStoryboard(nova = false) {
  if (!exigeTriagem()) return false;
  const o = opcoesPlano();
  if (!o.musica) { aviso("Escolha a música."); return false; }
  if (ocupado.v) return false;
  ocupado.v = true; $("#storyboard").classList.add("ocupado");
  $("#sb-resumo").textContent = "montando o storyboard…";
  try {
    E.sb = await api("/api/plano/montar", { pasta: E.pasta, formato: E.formato, opcoes: o, nova });
    renderStoryboard();
    return true;
  } catch (e) { aviso(e.message); renderStoryboard(); return false; }
  finally { ocupado.v = false; $("#storyboard").classList.remove("ocupado"); }
}
function renderStoryboard() {
  const box = $("#sb-planos"), p = E.sb?.plano;
  $("#bt-regerar").disabled = $("#bt-previa").disabled = !p;
  if (!p) {
    $("#sb-resumo").textContent = "";
    vazio(box, E.voo?.triagem ? "Clique em <b>Montar storyboard</b> para ver o plano antes de renderizar (leva segundos)."
      : "Rode a triagem primeiro.");
    $("#sb-previa").innerHTML = "";
    return;
  }
  const trav = p.planos.filter(x => x.travado).length;
  const velho = desatualizado();
  $("#sb-resumo").innerHTML = `${esc(p.musica.split("\\").pop())} · ${fmtS(p.duracao)} · ${p.planos.length} planos · versão ${p.versao_montagem}`
    + (trav ? ` · ${trav} travado${trav > 1 ? "s" : ""}` : "") + (p.editado ? " · editado à mão" : "")
    + (p.final ? ` · <span class="ok">gerado</span>` : "")
    + (velho ? ` · <span class="alerta" title="as opções acima mudaram depois de montar">opções mudaram — monte de novo para aplicar</span>` : "");
  const vert = p.formato === "reels";
  const frac = (9 / 16) / (16 / 9);  // largura do recorte 9:16 num quadro 16:9
  box.className = "sb-planos " + (vert ? "vert" : "horiz");
  box.innerHTML = "";
  p.planos.forEach((pl, k) => {
    const v = E.sb.visual?.[k] || {};
    const el = document.createElement("div");
    el.className = "sb-plano" + (pl.travado ? " travado" : "") + (v.sumiu ? " sumiu" : "");
    el.dataset.n = pl.n;
    let pos = "50%", tam = "cover";
    if (vert && pl.orientacao === "horizontal") { tam = "auto 100%"; pos = `${v.x == null ? 50 : Math.min(100, Math.max(0, (v.x - frac / 2) / (1 - frac) * 100))}% 50%`; }
    el.innerHTML = `
      <div class="sb-img" style="background-image:url('${v.img ? arq(v.img) : ""}');background-size:${tam};background-position:${pos}">
        <span class="tag">${String(pl.n).padStart(2, "0")}${k === 0 ? " · gancho" : ""}</span>
        ${v.estrela ? '<span class="sb-estrela" title="★ obrigatória">★</span>' : ""}
        ${pl.travado ? '<span class="sb-cad" title="travado">🔒</span>' : ""}
      </div>
      <div class="sb-info"><b>${pl.cena}</b> <span class="mudo">${esc(v.curto || curto(pl.arquivo))}${v.manobra ? " · " + esc(v.manobra) : ""}</span>
        <div class="mudo">${fmtS(pl.dur_saida)} · nota ${(+pl.nota).toFixed(1)}${pl.rampa > 1 ? " · rampa" : ""}${v.sumiu ? " · cena saiu da triagem" : ""}</div></div>
      <div class="sb-ctl">
        <button class="ic menos" title="uma batida a menos">−</button>
        <span class="bat" title="duração em batidas da música">${pl.batidas}</span>
        <button class="ic mais" title="uma batida a mais">+</button>
        <button class="ic trava" title="${pl.travado ? "destravar" : "travar: Outra versão não mexe neste plano"}">${pl.travado ? "🔒" : "🔓"}</button>
        <button class="ic troca" title="trocar a cena deste plano">⇄</button>
      </div>`;
    $(".menos", el).onclick = () => pl.batidas > 1 && editarPlano({ acao: "batidas", n: pl.n, batidas: pl.batidas - 1 });
    $(".mais", el).onclick = () => editarPlano({ acao: "batidas", n: pl.n, batidas: pl.batidas + 1 });
    $(".trava", el).onclick = () => editarPlano({ acao: "travar", n: pl.n, travado: !pl.travado });
    $(".troca", el).onclick = () => abrirTroca(pl);
    arrastavel(el, $(".sb-img", el), pl.n);
    box.appendChild(el);
  });
  const pv = E.sb.previa;
  $("#sb-previa").innerHTML = pv ? `<div class="sb-previa"><div class="mudo">Prévia rápida (540p) · ${new Date(pv.mtime * 1000).toLocaleTimeString()}</div>
    <video class="${vert ? "v916p" : "v169p"}" src="${arq(pv.rel, pv.mtime)}" controls></video></div>` : "";
}
// arrastar um plano pela imagem e soltar sobre outro: ele vai para aquela posição (eventos de ponteiro:
// mouse e toque; um clique simples não arrasta)
function arrastavel(el, alca, n) {
  let ini = null, alvo = null;
  const plano = ev => document.elementFromPoint(ev.clientX, ev.clientY)?.closest("#sb-planos .sb-plano");
  alca.onpointerdown = ev => { if (ev.button === 0) { ini = [ev.clientX, ev.clientY]; alca.setPointerCapture(ev.pointerId); } };
  alca.onpointermove = ev => {
    if (!ini) return;
    if (!el.classList.contains("arrastando") && Math.hypot(ev.clientX - ini[0], ev.clientY - ini[1]) < 8) return;
    el.classList.add("arrastando");
    const p = plano(ev);
    if (alvo && alvo !== p) alvo.classList.remove("alvo");
    alvo = p && p !== el ? p : null;
    if (alvo) alvo.classList.add("alvo");
  };
  alca.onpointerup = alca.onpointercancel = ev => {
    const arrastou = el.classList.contains("arrastando");
    el.classList.remove("arrastando"); alvo?.classList.remove("alvo");
    const para = arrastou && ev.type === "pointerup" ? +plano(ev)?.dataset.n : 0;
    ini = alvo = null;
    if (para && para !== n) editarPlano({ acao: "mover", n, para });
  };
}
async function abrirTroca(pl) {
  $("#tr-titulo").textContent = `Trocar a cena do plano ${String(pl.n).padStart(2, "0")} (${fmtS(pl.dur_saida)})`;
  const box = $("#tr-lista");
  box.innerHTML = '<div class="mudo">carregando…</div>';
  $("#trocar").showModal();
  try {
    const r = await api(`/api/plano/sugestoes?pasta=${enc(E.pasta)}&formato=${E.formato}&n=${pl.n}`);
    box.innerHTML = r.cenas.length ? "" : '<div class="vazio">Nenhuma outra cena tem material para esta duração.</div>';
    for (const c of r.cenas) {
      const b = document.createElement("button");
      b.className = "tr-cena" + (c.selecionada ? "" : " fora") + (c.usada ? " usada" : "");
      b.innerHTML = `<div class="img" style="background-image:url('${c.miniatura ? arq("_saida/triagem/" + c.miniatura) : ""}')">
          <span class="nota">${c.nota.toFixed(1)}</span>${c.estrela ? '<span class="tag">★</span>' : ""}</div>
        <div><b>${c.id}</b> <span class="mudo">${curto(c.arquivo)} · ${c.duracao.toFixed(1)}s</span></div>
        <div class="mudo">${esc(c.manobra || "")}${c.usada ? " · já no vídeo" : ""}${c.selecionada ? "" : " · fora da seleção"}</div>`;
      b.onclick = () => { $("#trocar").close(); editarPlano({ acao: "trocar", n: pl.n, cena: c.id }); };
      box.appendChild(b);
    }
  } catch (e) { box.innerHTML = `<div class="vazio">${esc(e.message)}</div>`; }
}
$("#tr-fechar").onclick = () => $("#trocar").close();
$("#bt-montar").onclick = async () => {
  const p = E.sb?.plano;
  if (p && (p.editado || p.planos.some(x => x.travado))
      && !confirm("Montar de novo descarta as edições e travas do storyboard atual. Continuar?")) return;
  if (await montarStoryboard(false)) aviso("Storyboard montado. Edite à vontade e clique em Gerar vídeo.", "info", 3500);
};
$("#bt-regerar").onclick = () => {
  const trav = E.sb?.plano?.planos.filter(x => x.travado).length || 0;
  editarPlano({ acao: "regerar" }, trav ? `Nova versão: ${trav} plano(s) travado(s) mantido(s), o resto sorteado.`
    : "Nova versão com outras cenas e cortes.");
};
// garante um storyboard atual antes de renderizar (monta se não houver ou se as opções mudaram sem edições)
async function storyboardPronto() {
  const p = E.sb?.plano;
  if (!p) return montarStoryboard(false);
  if (!desatualizado()) return true;
  if (!p.editado && !p.planos.some(x => x.travado)) return montarStoryboard(false);
  return confirm("As opções mudaram depois de montar o storyboard, que tem edições suas. Gerar com o storyboard como está?\n"
    + "(Cancelar para conferir; Montar storyboard aplica as opções novas, descartando as edições.)");
}
$("#bt-previa").onclick = async () => {
  if (!exigeTriagem() || !(await storyboardPronto())) return;
  rodar(comandoFormato(), { ...opcoesRender(), previa: true }, carregarStoryboard);
};
$("#bt-gerar").onclick = async () => {
  if (!exigeTriagem() || !(await storyboardPronto())) return;
  $("#res-montar").innerHTML = "";
  rodar(comandoFormato(), opcoesRender(), async () => {
    await carregarVoo();
    const f = E.voo.finais[0];
    if (f) $("#res-montar").innerHTML = blocoFinal(f, true);
    ligarBotoesFinais($("#res-montar"));
  });
};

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
    <div class="info"><span><b>${esc(f.nome)}</b><br><span class="mudo">${f.mb} MB</span></span>
      <button class="sec mini" data-abrir="${esc(f.rel)}">mostrar na pasta</button></div></div>`;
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
const ETAPAS = { analise: "analisando", planos: "planos", audio: "áudio", juntar: "juntando", takes: "takes" };
function acompanhar(j) {
  const t = $("#tarefa");
  t.classList.remove("oculto", "ok", "falhou");
  $$("button.pri, #bt-previa, #bt-montar, #bt-regerar").forEach(b => b.disabled = true);
  clearInterval(poll);
  const atualizar = j => {
    const previa = j.log.some(l => l.includes("prévia rápida"));
    $("#tarefa-titulo").textContent = previa ? "Prévia rápida" : (NOMES[j.comando] || j.comando);
    const barra = $("#tarefa-barra");
    if (j.progresso == null && j.rodando) barra.classList.add("indef");
    else { barra.classList.remove("indef"); barra.style.width = `${Math.round((j.progresso ?? (j.codigo === 0 ? 1 : 0)) * 100)}%`; }
    const fim = j.rodando ? Date.now() / 1000 : j.fim;
    let tempo = `${Math.round(fim - j.inicio)}s`;
    if (j.rodando && j.restante_s != null) tempo += ` · ~${j.restante_s < 60 ? j.restante_s + " s" : Math.round(j.restante_s / 60) + " min"} restantes`;
    if (j.rodando && j.etapa && ETAPAS[j.etapa]) tempo = `${ETAPAS[j.etapa]} · ` + tempo;
    $("#tarefa-tempo").textContent = tempo;
    const log = $("#tarefa-log"); const noFim = log.scrollTop + log.clientHeight >= log.scrollHeight - 5;
    log.textContent = j.log.join("\n"); if (noFim) log.scrollTop = log.scrollHeight;
    if (!j.rodando && j.codigo !== null) {
      clearInterval(poll);
      $$("button.pri, #bt-montar").forEach(b => b.disabled = false);
      renderStoryboard();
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
