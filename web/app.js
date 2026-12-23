// Edito Drone — interface local
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const enc = encodeURIComponent;

const guardado = (k, padrao) => { try { const v = localStorage.getItem(k); return v === null ? padrao : JSON.parse(v); } catch { return padrao; } };
const guardar = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} };

const COR_PADRAO = { look: "natural", intensidade: 1, lut: "", lut_intensidade: 0.7 };
const E = {
  pasta: guardado("pasta", ""),
  voo: null,
  inicio: null,
  filtro: "todas",
  ordem: guardado("t-ordem", "voo"),
  formato: guardado("formato", "reels"),
  cor: { ...COR_PADRAO },
  sb: null,        // storyboard (rascunho do plano) do formato atual (do recorte, se houver um escolhido)
  recorte: "",     // recorte escolhido ("" = triagem geral): vale para Triagem, Gerar vídeo e Takes
  aposJob: null,
};

const NOMES = { triagem: "Triagem", cor: "Comparando cores", vertical: "Enquadramento 9:16",
  reels: "Gerando Reels", youtube: "Gerando vídeo do YouTube", takes: "Exportando takes", tracado: "Filme do traçado", ilusao: "Ilusão", pixel: "Pixel art" };

// ------------------------------------------------------------------ utilidades
async function api(url, corpo) {
  let r;
  try {
    r = await fetch(url, corpo === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) });
  } catch { throw new Error("o Edito Drone não está respondendo: a janela dele foi fechada? Abra de novo pelo atalho."); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.erro || `erro ${r.status}`);
  return j;
}
const arq = (rel, v = "") => `/arquivo?pasta=${enc(E.pasta)}&rel=${enc(rel)}&v=${v}`;
// a miniatura de um take que entra girado 90° (câmera para baixo: dronetools/girar.py), girada pelo servidor
const girada = (url, g) => url && g ? `${url}&girar=${g}` : url;
function aviso(msg, tipo = "erro", ms = 6000) {
  const a = $("#aviso"); a.textContent = msg; a.className = tipo === "info" ? "info" : "";
  clearTimeout(aviso.t); aviso.t = setTimeout(() => a.classList.add("oculto"), ms);
}
const fmtT = s => `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, "0")}`;
const fmtS = s => `${(+s).toFixed(1).replace(".", ",")} s`;
// mesmo critério de midia.nome_curto: número da DJI, senão número final do nome, senão o começo
const curto = a => {
  const melhor = a.match(/^\d{4}-\d\d-\d\d (.+)\.\w+$/); if (melhor) return melhor[1].slice(0, 28);  // biblioteca: voo e cena
  const dji = a.match(/_(\d{4})_[A-Z]?\./); if (dji) return dji[1];
  const stem = a.replace(/\.[^.]+$/, ""), fim = stem.match(/(\d+)$/);
  return fim ? "#" + fim[1] : stem.slice(0, 14);
};
const stem = a => a.replace(/\.[^.]+$/, "");
const esc = t => String(t ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// funções da prévia ao vivo (web/previa.js, carregado depois deste arquivo)
const pv = (nome, ...a) => typeof window[nome] === "function" ? window[nome](...a) : undefined;
function vazio(el, txt) { el.innerHTML = `<div class="vazio">${txt}</div>`; }
// formato recortado (9:16, 4:5, 1:1): as cenas horizontais são recortadas; senão é 16:9 (YouTube)
const infoFmt = f => E.inicio?.formatos?.[f] || { largura: 1080, altura: 1920, recortado: f === "reels" };
const recortado = f => !!infoFmt(f).recortado;
const aceitaTrios = f => infoFmt(f).altura > infoFmt(f).largura;    // 3 takes juntos: só em vídeo em pé (dronetools/faixas.py)
// as imagens de uma cena com 3 takes, uma em cada faixa, de cima para baixo; `ys`: num take vertical, onde fica a tira
// que aparece (% da altura, 0 = em cima)
const tresImagens = (urls, ys = []) => `<div class="tres">${urls.map((u, i) => `<i${u ? ` style="background-image:url('${u}')${ys[i] != null ? `;background-position:50% ${ys[i]}%` : ""}"` : ""}></i>`).join("")}</div>`;
const fmtDoNome = nome => (nome.match(/_(reels|feed45|quadrado|youtube1080|youtube)(?:_v\d+)?\.mp4$/) || [])[1];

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
    if (v.melhores) E.melhores = { pasta: v.pasta, total: v.videos };
    const o = new Option(`${v.melhores ? "♥ " : ""}${v.nome} (${v.videos})${v.triado ? " ✓" : ""}`, v.pasta);
    sel.add(o);
  }
  $("#encoders").textContent = `vídeo: ${E.inicio.encoder_h264} / ${E.inicio.encoder_hevc}`;
  montarCor();
  montarFormato();
  montarConfig();
  montarTakes();
  botaoMelhores();
  $("#t-ordem").value = E.ordem;
  if (E.pasta) await escolherVoo(E.pasta);
  const j = await api("/api/job");
  if (j.rodando) acompanhar(j);
}

async function escolherVoo(pasta) {
  enviarProjeto();  // o que ficou pendente é do voo que está saindo
  E.pasta = pasta; guardar("pasta", pasta);
  const sel = $("#sel-voo");
  if (pasta && ![...sel.options].some(o => o.value === pasta)) sel.add(new Option(pasta.split("\\").pop(), pasta));
  sel.value = pasta;
  $("main").inert = true;  // até abrir, a tela ainda é do voo anterior: um clique iria para o voo errado
  await carregarVoo();
}

async function carregarVoo() {
  if (!E.pasta) return;
  const pasta = E.pasta;
  let voo = null, erro;
  try { voo = await api(`/api/voo?pasta=${enc(pasta)}`); } catch (e) { erro = e; }
  if (E.pasta !== pasta) return;  // já trocou de voo: esta resposta é do anterior
  $("main").inert = false;
  E.voo = voo;
  if (erro) return aviso(erro.message);
  E.melhores = E.voo.melhores; botaoMelhores();
  infoVoo();
  if (E.vooAplicado !== E.pasta) {  // só ao abrir o voo: depois de uma tarefa, o que está nos campos fica
    $("#m-final_tracado").checked = false; $("#m-final_voo").hidden = true;
    aplicarProjeto(E.voo.projeto || {});
    E.vooAplicado = E.pasta; E.sbChave = null;
  }
  for (const a of E.voo.avisos || []) aviso(a, "erro", 12000);
  E.recorte = guardado("recorte:" + E.pasta, "");
  renderRecortes();
  renderTriagem(); renderHiperlapses(); renderCorRes(); renderFinais(); renderLugares();
  E.perfil = null; corVooNovo(); if ($("#aba-cor").classList.contains("ativa")) abrirCor();
  carregarStoryboard();
  if ($("#aba-vertical").classList.contains("ativa")) carregarVertical();
  if ($("#aba-takes").classList.contains("ativa")) infoTakes();
  if ($("#aba-tracado").classList.contains("ativa")) pv("carregarTracado");
  if ($("#aba-ilusoes").classList.contains("ativa")) pv("carregarIlusoes");
  if ($("#aba-pixel").classList.contains("ativa")) pv("carregarPixel");
}
function infoVoo() {
  const t = E.voo?.triagem;
  const hl = (E.voo.hiperlapses || []).length;
  $("#info-voo").innerHTML = `${E.voo.videos} vídeos` + (hl ? ` · ${hl} hiperlapse${hl > 1 ? "s" : ""}` : "")
    + ` · ${t ? `${t.resumo.cenas_selecionadas} cenas boas` : "não triado"}`
    + (t?.resumo?.estrelas ? ` · ${t.resumo.estrelas} ★` : "") + `<br>${E.voo.espaco_livre_gb} GB livres no disco`;
}

// ajustes guardados por voo em _edicao/projeto.json (o título de um voo não vaza para outro)
const CAMPOS_VOO = ["titulo", "subtitulo", "musica", "inicio_musica", "modelo_titulo"];
function aplicarProjeto(p) {
  const est = estiloDoVoo();
  porEstilo(est);
  $("#o-duracao").textContent = $("#m-duracao").value; ajustarPlanos();
  for (const k of CAMPOS_VOO) {
    // a última música usada serve de sugestão
    const padrao = k === "musica" ? guardado("m-musica", "") : k === "modelo_titulo" ? est?.modelo_titulo || "minimo" : "";
    $("#m-" + k).value = p[k] ?? padrao;
  }
  $("#k-nome").value = p.takes?.nome || ""; $("#k-destino").value = p.takes?.destino || "";
  $("#c-perfil").value = p.perfil_cor || "auto";
  // a cor gravada neste voo; num voo sem cor, a do estilo em que ele abre (e não a do voo aberto antes)
  E.cor = p.cor ? corQueExiste({ ...COR_PADRAO, ...p.cor }, true) : corDoEstilo(est);
  sincronizarCor();
  analisarMusica();
}
// os ajustes esperam 400 ms para irem juntos; cada lote pertence a um voo, e trocar de voo envia o lote na hora
let projetoT, projetoPend = {}, projetoPasta = null;
function enviarProjeto() {
  clearTimeout(projetoT);
  const pasta = projetoPasta, ajustes = projetoPend;
  projetoPend = {};
  if (!pasta || !Object.keys(ajustes).length) return;
  api("/api/projeto", { pasta, ajustes })
    .then(p => { if (E.voo && E.pasta === pasta) E.voo.projeto = p; })
    .catch(e => aviso(e.message));
}
function salvarProjeto(ajustes) {
  if (!E.pasta) return;
  if (projetoPasta !== E.pasta) enviarProjeto();
  projetoPasta = E.pasta;
  Object.assign(projetoPend, ajustes);
  clearTimeout(projetoT);
  projetoT = setTimeout(enviarProjeto, 400);
}

// ------------------------------------------------------------------ abas
$$("#passos button").forEach(b => b.onclick = () => {
  $$("#passos button").forEach(x => x.classList.toggle("ativo", x === b));
  $$(".aba").forEach(a => a.classList.toggle("ativa", a.id === "aba-" + b.dataset.aba));
  if (b.dataset.aba === "vertical") carregarVertical();
  if (b.dataset.aba === "finais") renderFinais();
  if (b.dataset.aba === "montar") carregarStoryboard();
  if (b.dataset.aba === "cor") abrirCor();
  if (b.dataset.aba === "takes") infoTakes();
  if (b.dataset.aba === "tracado") pv("carregarTracado");
  if (b.dataset.aba === "ilusoes") pv("carregarIlusoes");
  if (b.dataset.aba === "pixel") pv("carregarPixel");
  if (b.dataset.aba === "config") carregarConfig();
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
// 16:9 / 9:16, ou 4:3 nas fotos (hiperlapse): a resolução vem do resumo do arquivo
function tagFormato(c) {
  const a = (E.voo.triagem.arquivos || []).find(x => x.arquivo === c.arquivo);
  const [w, h] = (a?.resolucao || "").split("x").map(Number);
  const quatroTres = w && h && Math.abs(Math.max(w, h) / Math.min(w, h) - 4 / 3) < 0.02;
  return c.orientacao === "vertical" ? (quatroTres ? "3:4" : "9:16") : (quatroTres ? "4:3" : "16:9");
}
function cartaoCena(c) {
  const t = E.voo.triagem;
  const d = document.createElement("div");
  d.dataset.id = c.id;
  const corNota = c.nota >= 7 ? "var(--verde)" : c.nota >= 5 ? "#e6b43c" : "var(--vermelho)";
  const fundo = c.miniatura ? arq("_saida/triagem/" + c.miniatura, t.gerado_em) : "";
  d.innerHTML = `
    <div class="img" style="background-image:url('${fundo}')">
      <span class="tag">${tagFormato(c)}</span>
      <span class="nota" style="color:${corNota}">${c.nota.toFixed(1)}</span>
      ${c.manobra ? `<span class="manobra" title="${esc(dicaManobra(c))}">${esc(c.manobra)}</span>` : ""}
      <span class="acoes">
        <button class="ic melhor"></button>
        <button class="ic estrela" title="★ obrigatória nos vídeos">${c.estrela ? "★" : "☆"}</button>
        <button class="ic play" title="abrir o player: ver o trecho e ajustar início/fim">▶</button>
      </span>
      <span class="rec-tag" title="está no recorte escolhido">✂ recorte</span>
      <span class="scrub"></span>
    </div>
    <div class="info"><b>${c.id}</b>${c.manual ? ' <span class="manual" title="escolhida ou ajustada à mão">✎</span>' : ""}
      <span class="mudo">${curto(c.arquivo)} · ${c.inicio.toFixed(1)}–${c.fim.toFixed(1)}s (${c.duracao.toFixed(1)}s)</span>
      <div class="estado"></div></div>`;
  const atualizar = () => {
    d.className = "cena " + estadoCena(c) + (c.estrela ? " estrela" : "") + (noRecorte(c) ? " no-recorte" : "");
    d.dataset.estado = c.selecionada ? "sel" : "desc";
    $(".estado", d).textContent = textoEstado(c);
    $(".ic.estrela", d).textContent = c.estrela ? "★" : "☆";
    const m = $(".ic.melhor", d), indo = GUARDANDO.has(c.id);
    m.textContent = indo ? "…" : noMelhores(c) ? "♥" : "♡"; m.disabled = indo; m.title = dicaMelhor(c);
  };
  d.atualizar = atualizar;
  atualizar();
  // com um recorte escolhido, o clique põe/tira a cena do recorte (Shift: o arquivo inteiro); sem, inclui/tira
  d.onclick = ev => recorteAtual() ? alternarRecorte(c, ev.shiftKey) : editarCena(c, { selecionada: !c.selecionada });
  $(".ic.estrela", d).onclick = ev => { ev.stopPropagation(); editarCena(c, { estrela: !c.estrela }); };
  $(".ic.melhor", d).onclick = ev => { ev.stopPropagation(); alternarMelhor(c); };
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
      await atualizarRecortes();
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
  const hl = (E.voo?.triagem?.arquivos || []).find(a => a.arquivo === c.arquivo)?.hiperlapse;
  if (hl) return `hiperlapse: ${hl.fotos} fotos a cada ${String(hl.intervalo_s ?? "?").replace(".", ",")} s · `
    + `${hl.quadros_por_foto} quadro${hl.quadros_por_foto > 1 ? "s" : ""} por foto · estabilização ${ROTULO_ESTAB[hl.estabilizacao] || "desligada"}`;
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
    const ok = E.filtro === "todas" || (E.filtro === "estrela" ? c?.estrela
      : E.filtro === "melhor" ? c && noMelhores(c) : E.filtro === "recorte" ? c && noRecorte(c) : d.dataset.estado === E.filtro);
    d.classList.toggle("oculto", !ok);
  });
}
$$("#filtro-triagem button").forEach(b => b.onclick = () => {
  E.filtro = b.dataset.f;
  $$("#filtro-triagem button").forEach(x => x.classList.toggle("ativo", x === b));
  aplicarFiltro();
});
// ------------------------------------------------------------------ melhores takes (♥, a biblioteca de todos os voos)
const GUARDANDO = new Set();  // ids sendo copiados para a biblioteca
const noMelhores = c => !!E.voo?.melhores?.ids.includes(c.id);
const dicaMelhor = c => noMelhores(c) ? "está em Melhores takes: clique para tirar" : "guardar uma cópia em Melhores takes, na qualidade e cor originais";
function botaoMelhores() {
  const m = E.melhores, b = $("#bt-melhores");
  b.hidden = !m?.total;
  b.innerHTML = `<span>♥</span> Melhores takes (${m?.total || 0})`;
  b.classList.toggle("ativo", !!E.voo?.melhores?.biblioteca);
  const o = [...$("#sel-voo").options].find(o => o.value && o.value === m?.pasta);
  if (o) o.text = `♥ Melhores takes (${m.total})`;
}
$("#bt-melhores").onclick = async () => {
  await escolherVoo(E.melhores.pasta);
  // takes guardados desde a última vez: a triagem da biblioteca só mede os novos, em segundos
  if (E.voo?.melhores?.novos && !$("#bt-triagem").disabled) { $("#aviso").classList.add("oculto"); $("#bt-triagem").click(); }
};
async function alternarMelhor(c) {
  if (GUARDANDO.has(c.id)) return;
  const pasta = E.pasta, tem = noMelhores(c), m = E.voo.melhores;
  if (tem) {
    const original = !m.biblioteca || m.takes[c.arquivo]?.original;
    if (!confirm("Tirar este take dos Melhores? A cópia guardada é apagada.\n\n" + (original ? "O vídeo original continua no voo."
      : "ATENÇÃO: não achei o vídeo original no voo dele. Esta pode ser a única cópia."))) return;
  }
  const atualizar = () => { $(`#grade-triagem .cena[data-id="${c.id}"]`)?.atualizar(); aplicarFiltro(); if (ED.cena?.id === c.id) atualizarEditor(); };
  GUARDANDO.add(c.id); atualizar();
  try {
    const r = await api("/api/melhores", { pasta, id: c.id, guardar: !tem });
    GUARDANDO.delete(c.id);
    if (E.pasta !== pasta) { E.melhores = r; return botaoMelhores(); }
    if (r.biblioteca) { $("#editor").close(); return carregarVoo(); }
    E.voo.melhores = E.melhores = r;
    botaoMelhores();
    if (!tem) aviso(`Guardado em Melhores takes: ${r.total} take${r.total > 1 ? "s" : ""}, ${String(r.gb).replace(".", ",")} GB.`, "info", 3500);
  } catch (e) { aviso(e.message); }
  finally { GUARDANDO.delete(c.id); if (E.pasta === pasta) atualizar(); }
}
// ------------------------------------------------------------------ recortes (cenas de um vídeo à parte)
const recorteAtual = () => (E.voo?.recortes || []).find(r => r.recorte === E.recorte) || null;
const noRecorte = c => !!recorteAtual()?.ids.includes(c.id);
function renderRecortes() {
  const lista = E.voo?.recortes || [];
  if (E.recorte && !lista.some(r => r.recorte === E.recorte)) E.recorte = "";
  for (const sel of $$(".sel-recorte")) {
    sel.innerHTML = "";
    sel.add(new Option(sel.id === "t-recorte" ? "triagem (usar / não usar)" : "selecionadas na triagem (vídeo geral)", ""));
    for (const r of lista) sel.add(new Option(`✂ ${r.nome} (${r.cenas} cena${r.cenas === 1 ? "" : "s"})`, r.recorte));
    if (sel.id === "t-recorte" && E.voo?.triagem) sel.add(new Option("+ novo recorte…", "__novo"));
    sel.value = E.recorte;
  }
  const r = recorteAtual();
  document.body.classList.toggle("com-recorte", !!r);
  $("#bt-recorte-apagar").hidden = $("#f-recorte").hidden = !r;
  if (!r && E.filtro === "recorte") {
    E.filtro = "todas";
    $$("#filtro-triagem button").forEach(x => x.classList.toggle("ativo", x.dataset.f === "todas"));
  }
  const faixa = $("#faixa-recorte");
  faixa.hidden = !r;
  if (r) faixa.innerHTML = `Escolhendo cenas para o recorte <b>✂ ${esc(r.nome)}</b>: clique numa cena para pôr ou tirar
    (<b>Shift</b>+clique = todas as cenas do mesmo arquivo). O usar/não usar da triagem não muda.
    · <span>${r.cenas} cena${r.cenas === 1 ? "" : "s"} · ${fmtS(r.duracao_s)} de material</span>`
    + (r.nunca ? ` · <span class="alerta">${r.nunca} marcada${r.nunca > 1 ? "s" : ""} ⛔ fica${r.nunca > 1 ? "m" : ""} de fora</span>` : "");
  infoRecorte();
  if (ED.cena) atualizarEditor();
}
// quanto material o recorte tem para o vídeo pedido (pouco material = cenas repetidas em outros trechos)
function infoRecorte() {
  const r = recorteAtual(), el = $("#m-recorte-info");
  if (!r) { el.innerHTML = ""; return; }
  const horiz = !recortado(E.formato);
  const n = horiz ? r.horizontais : r.cenas, mat = horiz ? r.duracao_horizontais_s : r.duracao_s;
  const dur = +$("#m-duracao").value;
  el.innerHTML = `<b>✂ ${esc(r.nome)}</b>: ${n} cena${n === 1 ? "" : "s"}${horiz ? " que entram no 16:9" : ""} · ${fmtS(mat)} de material`
    + (!n ? ` · <span class="alerta">nenhuma cena pode entrar neste formato</span>`
      : mat < dur ? ` · <span class="alerta">pouco para ${dur} s: ${$("#m-repetir").checked ? "as cenas vão se repetir em outros trechos" : "o vídeo vai sair mais curto, para não repetir cena"}</span>` : "");
}
// um recorte por lugar do voo (GPS): clique, dê um nome e ele já vem com as cenas dali
async function renderLugares() {
  const faixa = $("#faixa-lugares"), pasta = E.pasta;
  faixa.hidden = true;
  if (!pasta || !E.voo?.triagem || E.recorte) return;
  let lista;
  try { lista = (await api(`/api/recortes/sugestoes?pasta=${enc(pasta)}`)).sugestoes; }
  catch { return; }  // é só uma sugestão: sem ela a triagem segue igual
  if (pasta !== E.pasta || E.recorte || !lista.length) return;
  faixa.innerHTML = `<span class="mudo">${E.voo.melhores?.biblioteca ? "Fazer um compilado só de:"
    : "Este voo passou por mais de um lugar. Fazer um vídeo só de um deles:"}</span>`;
  for (const s of lista) {
    const b = document.createElement("button");
    b.className = "sec mini";
    b.title = s.recorte ? "põe no recorte os takes guardados depois da última mudança nele"
      : E.voo.melhores?.biblioteca ? "cria um recorte com os takes filmados nesse período; depois você tira ou põe os que quiser"
      : "cria um recorte com as cenas boas deste lugar; depois você tira ou põe as que quiser";
    b.innerHTML = `<span class="mini-lugar" style="background-image:url('${s.miniatura ? arq("_saida/triagem/" + s.miniatura) : ""}')"></span>${esc(s.nome)} · ${s.recorte ? `+ ${s.ids.length} take${s.ids.length > 1 ? "s novos" : " novo"}` : `${s.ids.length} cenas`} · ${fmtS(s.duracao_s)}`;
    b.onclick = async () => {
      if (s.recorte) {
        try {
          E.voo.recortes = (await api("/api/recortes", { pasta: E.pasta, acao: "cenas", recorte: s.recorte, ids: s.ids, incluir: true })).recortes;
          escolherRecorte(s.recorte);
        } catch (e) { aviso(e.message); }
        return;
      }
      const nome = prompt("Nome do recorte:", s.nome);
      if (!nome || !nome.trim()) return;
      try {
        const r = await api("/api/recortes", { pasta: E.pasta, acao: "criar", nome, ids: s.ids });
        E.voo.recortes = r.recortes; escolherRecorte(r.criado);
        aviso(`Recorte criado com ${s.ids.length} cenas: clique numa cena para pôr ou tirar.`, "info", 6000);
      } catch (e) { aviso(e.message); }
    };
    faixa.appendChild(b);
  }
  faixa.hidden = false;
}
async function escolherRecorte(v) {
  if (v === "__novo") {
    renderRecortes();  // volta o seletor para o que estava enquanto pergunta o nome
    const nome = prompt("Nome do recorte (ex.: motoqueiro azul):");
    if (!nome || !nome.trim()) return;
    try {
      const r = await api("/api/recortes", { pasta: E.pasta, acao: "criar", nome });
      E.voo.recortes = r.recortes; v = r.criado;
      aviso("Recorte criado: clique nas cenas que entram nele (Shift+clique pega o arquivo inteiro).", "info", 6000);
    } catch (e) { aviso(e.message); return; }
  }
  E.recorte = v || ""; guardar("recorte:" + E.pasta, E.recorte);
  renderRecortes();
  $$("#grade-triagem .cena").forEach(d => d.atualizar?.());
  aplicarFiltro();
  renderLugares();
  carregarStoryboard();
  if ($("#aba-takes").classList.contains("ativa")) infoTakes();
}
$$(".sel-recorte").forEach(sel => sel.onchange = () => escolherRecorte(sel.value));
async function atualizarRecortes() {
  if (!E.pasta) return;
  try { E.voo.recortes = (await api(`/api/recortes?pasta=${enc(E.pasta)}`)).recortes; renderRecortes(); }
  catch (e) { aviso(e.message); }
}
async function alternarRecorte(c, arquivoInteiro = false) {
  const r = recorteAtual(); if (!r) return;
  const incluir = !noRecorte(c);
  // arquivo inteiro: sem as ⛔ e sem os pedaços que você mesmo cortou de uma cena
  const ids = arquivoInteiro ? E.voo.triagem.cenas.filter(x => x.arquivo === c.arquivo
    && (!incluir || (!x.nunca && x.motivo !== "cortado à mão"))).map(x => x.id) : [c.id];
  try {
    const res = await api("/api/recortes", { pasta: E.pasta, acao: "cenas", recorte: r.recorte, ids, incluir });
    E.voo.recortes = res.recortes;
    renderRecortes();
    $$("#grade-triagem .cena").forEach(d => d.atualizar?.());
    aplicarFiltro();
    if (incluir && c.nunca && !arquivoInteiro) aviso(`${c.id} está marcada ⛔ na triagem: fica no recorte, mas não entra no vídeo até você liberar.`, "erro", 6000);
  } catch (e) { aviso(e.message); }
}
$("#bt-recorte-apagar").onclick = async () => {
  const r = recorteAtual(); if (!r) return;
  if (!confirm(`Apagar o recorte "${r.nome}"?\nSai a lista de cenas dele e o storyboard. A triagem e os vídeos prontos não mudam.`)) return;
  try {
    const res = await api("/api/recortes", { pasta: E.pasta, acao: "apagar", recorte: r.recorte });
    E.voo.recortes = res.recortes;
    escolherRecorte("");
  } catch (e) { aviso(e.message); }
};
// ------------------------------------------------------------------ hiperlapses do voo
const fmtMin = s => s >= 60 ? `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s` : `${Math.round(s)} s`;
const ROTULO_ESTAB = { travado: "travada (drone parado)", suavizado: "suavizada (drone andando)", sem: "desligada",
  falhou: "não deu para medir (pouca textura)" };
function renderHiperlapses() {
  const painel = $("#painel-hl"), lista = $("#lista-hl"), hls = E.voo?.hiperlapses || [];
  painel.hidden = !hls.length;
  if (!hls.length) return;
  const pendentes = hls.filter(h => !h.pronto).length;
  $("summary", painel).textContent = `🎞 ${hls.length} hiperlapse${hls.length > 1 ? "s" : ""}`
    + (pendentes ? ` · ${pendentes} para refazer na próxima triagem` : "");
  lista.innerHTML = "";
  for (const h of hls) lista.appendChild(linhaHiperlapse(h));
}
function linhaHiperlapse(h) {
  const d = document.createElement("div");
  d.className = "linha-hl";
  const o = h.opcoes, k = o.quadros_por_foto;
  const opc = [`<option value="auto"${o.automatico ? " selected" : ""}>automático (${fmtS(h.duracoes[h.quadros_auto])})</option>`]
    .concat(Object.entries(h.duracoes).map(([q, s]) =>
      `<option value="${q}"${!o.automatico && +q === k ? " selected" : ""}>${fmtS(s)} · ${q === "1" ? "só as fotos" : `${q} quadros por foto`}</option>`));
  const feito = h.pronto
    ? `vídeo pronto: ${fmtS(h.duracao_s)} · estabilização ${ROTULO_ESTAB[h.estabilizacao?.modo] || "?"}`
      + (h.zoom > 1.001 ? ` · corte de ${Math.round((h.zoom - 1) * 100)}%` : "")
      + (h.camera?.claroes?.length ? ` · ${h.camera.claroes.length} clarão(ões) mantido(s)` : "")
    : (h.duracao_s ? "muda na próxima triagem" : "o vídeo sai na próxima triagem");
  d.innerHTML = `
    <div class="nome-hl"><b>${esc(h.nome)}</b>
      <small>${h.fotos} fotos${h.intervalo_s ? ` a cada ${String(h.intervalo_s).replace(".", ",")} s · ${fmtMin(h.tempo_real_s)} de tempo real` : ""}</small></div>
    <label class="inline" title="quanto o hiperlapse dura no vídeo. Automático: uma foto por quadro, como o drone faz, ou o que for preciso para passar de 2 s, o mínimo para virar cena. Mais quadros por foto = mais lento (os do meio são criados pelo movimento entre as fotos)">Duração
      <select class="q-hl">${opc.join("")}</select></label>
    <label class="check" title="trava a imagem, descontando o giro do gimbal e o balanço (drone parado), ou suaviza o caminho (drone andando), com um corte pequeno nas bordas"><input type="checkbox" class="e-hl"${o.estabilizar ? " checked" : ""}> Estabilizar</label>
    <label class="check" title="a exposição e o branco automáticos mudam em degraus de uma foto para outra: cada tom, do chão ao céu, vira uma curva suave. Raios (uma ou duas fotos bem mais claras) ficam"><input type="checkbox" class="c-hl"${o.corrigir_camera ? " checked" : ""}> Tirar a cintilação</label>
    <span class="estado-hl${h.pronto ? "" : " pendente"}">${feito}</span>`;
  const salvar = async mudancas => {
    try {
      const r = await api("/api/hiperlapse", { pasta: E.pasta, nome: h.nome, ...mudancas });
      const i = E.voo.hiperlapses.findIndex(x => x.nome === h.nome);
      if (i >= 0) E.voo.hiperlapses[i] = r;
      renderHiperlapses();
    } catch (e) { aviso(e.message); renderHiperlapses(); }
  };
  $(".q-hl", d).onchange = e => salvar({ quadros_por_foto: e.target.value === "auto" ? null : +e.target.value });
  $(".e-hl", d).onchange = e => salvar({ estabilizar: e.target.checked });
  $(".c-hl", d).onchange = e => salvar({ corrigir_camera: e.target.checked });
  return d;
}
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
  const guardado = noMelhores(c), mel = $("#ed-melhor");
  mel.textContent = GUARDANDO.has(c.id) ? "copiando…" : guardado ? "♥ nos Melhores" : "♡ Guardar nos Melhores";
  mel.disabled = GUARDANDO.has(c.id); mel.title = dicaMelhor(c); mel.classList.toggle("ativo", guardado);
  const rec = recorteAtual(), dentro = noRecorte(c);
  $("#ed-recorte").hidden = !rec;
  if (rec) {
    $("#ed-recorte").textContent = dentro ? `✂ Tirar do recorte` : `✂ Pôr no recorte`;
    $("#ed-recorte").title = `recorte "${rec.nome}": não muda o usar/não usar`;
    $("#ed-recorte").classList.toggle("ativo", dentro);
  }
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
$("#ed-melhor").onclick = () => alternarMelhor(ED.cena);
$("#ed-nunca").onclick = () => editarCena(ED.cena, { nunca: !ED.cena.nunca });
$("#ed-recorte").onclick = () => alternarRecorte(ED.cena);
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

// ------------------------------------------------------------------ 3. recorte 9:16
const FRAC = (2160 * 9 / 16) / 3840;  // largura do recorte / largura do quadro
async function carregarVertical() {
  const g = $("#grade-vertical");
  if (!E.voo?.triagem) { vazio(g, "Rode a triagem primeiro."); return; }
  let d;
  try { d = await api(`/api/enquadramento?pasta=${enc(E.pasta)}`); } catch (e) { vazio(g, e.message); return; }
  const giradas = d.cenas.filter(c => c.girar).length;
  $("#resumo-vertical").textContent = `${d.cenas.length} cenas horizontais · ${d.verticais} já verticais passam direto`
    + (giradas ? ` · ${giradas} com a câmera para baixo entram giradas, inteiras` : "")
    + (d.tem_plano ? "" : " · ainda não calculado");
  g.innerHTML = "";
  if (!d.cenas.length) { vazio(g, "Nenhuma cena horizontal selecionada."); return; }
  for (const c of d.cenas) {
    const el = document.createElement("div");
    el.className = "cena vert sel";
    if (c.girar) {   // câmera reta para baixo (ou escolha sua): entra girada e inteira, sem recorte para mover
      el.classList.add("girada");
      el.innerHTML = `
        <div class="quadro" style="background-image:url('${c.img ? girada(arq(c.img), c.girar) : ""}')">
          <span class="tag">${c.id}</span><span class="nota">${c.nota.toFixed(1)}</span></div>
        <div class="controles">
          <div class="linha"><span class="mudo">${curto(c.arquivo)} · ${c.inicio.toFixed(1)}–${c.fim.toFixed(1)}s</span>
            <span class="manual" title="a câmera olhou reto para baixo: girada 90°, a imagem entra inteira no vídeo em pé">girada ${c.girar > 0 ? "↻" : "↺"} 90°</span></div>
          <button class="sec mini ajustar">Girar para o outro lado ou recortar…</button>
        </div>`;
      $(".ajustar", el).onclick = () => eqAbrir(c.id);
      g.appendChild(el);
      continue;
    }
    let x = c.x ?? 0.5;
    el.innerHTML = `
      <div class="quadro" style="background-image:url('${c.img ? arq(c.img) : ""}')"><div class="janela"></div>
        <span class="tag">${c.id}</span><span class="nota">${c.nota.toFixed(1)}</span></div>
      <div class="controles">
        <input type="range" min="${FRAC / 2}" max="${1 - FRAC / 2}" step="0.005" value="${x}">
        <div class="linha"><span class="mudo">${curto(c.arquivo)} · ${c.inicio.toFixed(1)}–${c.fim.toFixed(1)}s</span>
          <span class="modo"></span></div>
        <button class="sec mini ajustar">Seguir um assunto ou marcar à mão…</button>
      </div>`;
    $(".ajustar", el).onclick = () => eqAbrir(c.id);
    const jan = $(".janela", el), rng = $("input", el), modo = $(".modo", el), quadro = $(".quadro", el);
    const desenhar = () => { jan.style.left = `${(x - FRAC / 2) * 100}%`; jan.style.width = `${FRAC * 100}%`; };
    const rotulo = (manual) => {
      modo.innerHTML = manual ? `<span class="manual">${c.pontos ? (c.modo === "assunto" ? "segue o assunto" : "anda") : "manual"}</span> · <a href="#" class="auto">automático</a>`
        : `<span class="mudo">${c.modo ? "auto: " + c.modo + (c.pontos ? " (move)" : "") : "não calculado"}</span>`;
      const a = $(".auto", modo);
      if (a) a.onclick = async ev => {
        ev.preventDefault();
        await api("/api/enquadramento/cena", { pasta: E.pasta, id: c.id, automatico: true });
        aviso("De volta ao automático: a posição aparece aqui depois de Calcular enquadramento.", "info", 3500);
        c.modo = null; c.pontos = null;
        rotulo(false);
      };
    };
    const salvar = async () => {
      try { await api("/api/enquadramento/cena", { pasta: E.pasta, id: c.id, x }); c.modo = "fixo"; c.pontos = null; rotulo(true); }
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
  reels: { min: 15, max: 180 }, feed45: { min: 10, max: 180 }, quadrado: { min: 10, max: 180 },
  youtube: { min: 20, max: 240 }, youtube1080: { min: 20, max: 240 },
};  // a duração e os planos de partida vêm do estilo (web/estilos.js)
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
  montarEstilos(); porEstilo(estiloDoVoo());
  E.cor = corDoEstilo(estiloDoVoo()); sincronizarCor();
  for (const k of ["speed_ramp", "normalizar", "ordem", "repetir", "fps", "conform", "camera_lenta", "zoom_lento", "trios"]) $("#m-" + k).onchange = marcarDesatualizado;
  $("#m-inicio_musica").addEventListener("change", analisarMusica);
  for (const k of ["marca", "vinheta", "capa_linha"]) {
    $("#m-" + k).checked = guardado("m-" + k, true);
    $("#m-" + k).onchange = e => guardar("m-" + k, e.target.checked);
  }
  $("#m-final_tracado").onchange = escolherFinal;
  infoMarca();
  montarOnda();
  $("#m-duracao").oninput = e => { $("#o-duracao").textContent = e.target.value; analisarMusica(); infoRecorte(); marcarDesatualizado(); };
  $("#m-plano_min").oninput = () => { ajustarPlanos("min"); marcarDesatualizado(); };
  $("#m-plano_max").oninput = () => { ajustarPlanos("max"); marcarDesatualizado(); };
  $("#m-musica").addEventListener("change", analisarMusica);
  aplicarFormato(false);
  if ($("#m-musica").value) analisarMusica();
}
function aplicarFormato(reset) {
  if (!CFG_FMT[E.formato]) E.formato = "reels";
  const c = CFG_FMT[E.formato];
  $$("#formatos button").forEach(b => b.classList.toggle("ativo", b.dataset.fmt === E.formato));
  $("#l-m-capa_linha").hidden = !recortado(E.formato);   // é para a grade do perfil
  $("#l-m-trios").hidden = !aceitaTrios(E.formato);
  const d = $("#m-duracao"); d.min = c.min; d.max = c.max;
  if (reset) porDuracao(estiloDoVoo());
  $("#o-duracao").textContent = d.value;
  ajustarPlanos();
  analisarMusica();
  infoRecorte();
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
$("#bt-local").onclick = async () => {
  if (!exigeVoo()) return;
  try {
    const r = await api(`/api/local?pasta=${enc(E.pasta)}`);
    const t = $("#m-titulo");
    if (t.value.trim() && t.value.trim() !== r.titulo && !confirm(`Trocar o título por "${r.titulo}"?`)) return;
    t.value = r.titulo; salvarProjeto({ titulo: r.titulo }); marcarDesatualizado();
    aviso(`${r.titulo}: município mais perto do GPS do voo (sede a ${String(r.distancia_km).replace(".", ",")} km). Confira — perto de divisa pode ser o vizinho.`, "info", 7000);
  } catch (e) { aviso(e.message); }
};
// marca d'água e vinheta: só ligáveis se estiverem nas Configurações
function infoMarca() {
  const m = E.inicio?.marca || {};
  const vin = [m.abertura && "abertura", m.encerramento && "encerramento"].filter(Boolean);
  $("#m-marca").disabled = !m.marca; $("#m-vinheta").disabled = !vin.length;
  $("#m-marca-info").innerHTML = (!m.marca && !vin.length) ? `Logo e vinheta: escolha os arquivos em <a href="#" data-ir="config">Configurações</a>.`
    : `${m.marca ? "marca d'água configurada" : "sem marca d'água"} · ${vin.length ? "vinheta de " + vin.join(" e ") : "sem vinheta"}`;
  const a = $("[data-ir]", $("#m-marca-info"));
  if (a) a.onclick = ev => { ev.preventDefault(); $(`#passos [data-aba="config"]`).click(); };
}
// terminar com o traçado: vale para o vídeo que está sendo feito (a assinatura é o normal), por isso não fica lembrado
async function escolherFinal() {
  const cb = $("#m-final_tracado"), sel = $("#m-final_voo"), pasta = E.pasta;
  sel.hidden = true;
  if (!cb.checked) return;
  let voos = [];
  try { ({ voos } = await api(`/api/tracado?pasta=${enc(pasta)}`)); } catch (e) { aviso(e.message); }
  if (E.pasta !== pasta || !cb.checked) return;
  if (!voos.length) {
    cb.checked = false; cb.dispatchEvent(new Event("change", { bubbles: true }));
    return aviso("Estes takes não têm GPS gravado: não há traçado para pôr no final. O vídeo continua terminando com a assinatura.");
  }
  sel.innerHTML = `<option value="auto">voo: o da maior parte do vídeo</option>` + voos.map(v => `<option value="${esc(v.id)}">voo: ${esc(v.quando)} (${v.takes} take${v.takes > 1 ? "s" : ""})</option>`).join("");
  sel.hidden = voos.length < 2;
}
const finalTracado = () => $("#m-final_tracado").checked ? $("#m-final_voo").value || "auto" : "";
let analiseT, analiseN = 0;
function analisarMusica() {
  clearTimeout(analiseT);
  const cam = $("#m-musica").value.trim();
  if (!cam) { $("#m-info").textContent = ""; E.musica = null; desenharOnda(); return; }
  analiseT = setTimeout(async () => {
    const n = ++analiseN;
    if (!E.musica || E.musica.caminho !== cam) $("#m-info").textContent = "analisando a música (só na primeira vez: estrutura, seções e acentos)…";
    const ini = $("#m-inicio_musica").value;
    try {
      const r = await api(`/api/musica?caminho=${enc(cam)}&duracao=${$("#m-duracao").value}&formato=${E.formato}`
        + (ini !== "" ? `&inicio=${enc(ini)}` : ""));
      if (n !== analiseN) return;  // chegou uma resposta mais nova
      E.musica = { ...r, caminho: cam };
      $("#m-info").textContent = `${r.bpm} BPM${r.metro !== 4 ? ` (${r.metro}/4)` : ""} · ${r.secoes.length} seções · agito ${(+r.agito).toFixed(2)} · música de ${fmtT(r.duracao)}`;
      desenharOnda();
    } catch (e) { if (n === analiseN) { $("#m-info").textContent = e.message; E.musica = null; desenharOnda(); } }
  }, 350);
}

// forma de onda: seções (cor pelo nível de energia), frases, acentos e o trecho do vídeo (arrastável)
const NIVEL_COR = { forte: "rgba(240,160,64,.20)", "média": "rgba(240,160,64,.10)", calma: "rgba(120,140,170,.10)" };
const onda = { arrastando: false, x0: 0, ini0: 0, desloc: 0, tocando: false };
function montarOnda() {
  const cv = $("#m-canvas"), au = $("#m-audio");
  new ResizeObserver(() => desenharOnda()).observe(cv);
  const tempo = ev => { const r = cv.getBoundingClientRect(); return (ev.clientX - r.left) / r.width * (E.musica?.duracao || 1); };
  cv.onpointerdown = ev => {
    if (!E.musica || ev.button !== 0) return;
    const t = tempo(ev), m = E.musica;
    onda.arrastando = true; onda.x0 = t; onda.desloc = 0;
    // clicou fora do trecho: o trecho pula para lá (começando ali)
    onda.ini0 = (t >= m.inicio && t <= m.fim) ? m.inicio : t;
    if (onda.ini0 !== m.inicio) onda.desloc = 0;
    cv.setPointerCapture(ev.pointerId); cv.classList.add("arrastando");
    desenharOnda();
  };
  cv.onpointermove = ev => {
    if (!onda.arrastando) return;
    onda.desloc = tempo(ev) - onda.x0;
    desenharOnda();
  };
  cv.onpointerup = cv.onpointercancel = ev => {
    if (!onda.arrastando) return;
    onda.arrastando = false; cv.classList.remove("arrastando");
    if (ev.type !== "pointerup" || !E.musica) { desenharOnda(); return; }
    const alvo = encaixar(onda.ini0 + onda.desloc);
    onda.desloc = 0;
    if (Math.abs(alvo - E.musica.inicio) < 0.02) { desenharOnda(); return; }
    escolherInicio(alvo);
  };
  cv.ondblclick = () => escolherInicio(null);
  $("#m-auto").onclick = () => escolherInicio(null);
  $("#m-ouvir").onclick = () => {
    if (!E.musica) return;
    if (!au.paused) { au.pause(); return; }
    const src = `/api/musica/audio?caminho=${enc(E.musica.caminho)}`;
    if (au.dataset.src !== src) { au.src = src; au.dataset.src = src; }
    au.currentTime = E.musica.inicio; au.play().catch(e => aviso(e.message));
  };
  au.onplay = () => { $("#m-ouvir").textContent = "■ parar"; requestAnimationFrame(cursorOnda); };
  au.onpause = au.onended = () => { $("#m-ouvir").textContent = "▶ ouvir o trecho"; desenharOnda(); };
}
function cursorOnda() {
  const au = $("#m-audio");
  if (au.paused) return;
  if (E.musica && au.currentTime >= E.musica.fim) { au.pause(); return; }
  desenharOnda(au.currentTime);
  requestAnimationFrame(cursorOnda);
}
// início arrastado cai no começo de frase mais perto (ou no compasso, se a frase estiver longe)
function encaixar(t) {
  const m = E.musica, perto = (lista) => lista.reduce((a, b) => Math.abs(b - t) < Math.abs(a - t) ? b : a, lista[0]);
  const f = perto(m.frases), c = perto(m.compassos);
  const compasso = m.compassos.length > 1 ? m.compassos[1] - m.compassos[0] : 2;
  return Math.abs(f - t) <= compasso * 1.01 ? f : c;
}
function escolherInicio(t) {
  $("#m-inicio_musica").value = t == null ? "" : t.toFixed(2);
  salvarProjeto({ inicio_musica: $("#m-inicio_musica").value });
  analisarMusica(); marcarDesatualizado();
}
function desenharOnda(tocando) {
  const box = $("#m-onda"), cv = $("#m-canvas"), m = E.musica;
  box.classList.toggle("vazia", !m);
  if (!m) { $("#m-trecho").textContent = ""; return; }
  const dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  if (!W) return;
  cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  const X = t => t / m.duracao * W, topo = 14, alt = H - topo - 4;
  const css = getComputedStyle(document.documentElement);
  // seções
  g.font = "10.5px system-ui, sans-serif"; g.textBaseline = "top";
  for (const sc of m.secoes) {
    g.fillStyle = NIVEL_COR[sc.nivel] || NIVEL_COR["média"];
    g.fillRect(X(sc.inicio), topo, X(sc.fim) - X(sc.inicio) - 1, alt);
    g.fillStyle = css.getPropertyValue("--mudo") || "#999";
    if (X(sc.fim) - X(sc.inicio) > 22) g.fillText(sc.rotulo, X(sc.inicio) + 3, 1);
  }
  // forma de onda
  const meio = topo + alt / 2, dt = m.forma_dt;
  g.fillStyle = "rgba(220,220,230,.55)";
  m.forma.forEach((v, i) => { const x = X(i * dt), h = Math.max(1, v * alt * 0.92); g.fillRect(x, meio - h / 2, Math.max(1, X(dt) - 0.3), h); });
  // trecho (deslocado enquanto arrasta)
  const dur = m.fim - m.inicio;
  const ini = onda.arrastando ? Math.max(0, Math.min(m.duracao - dur, onda.ini0 + onda.desloc)) : m.inicio;
  const pri = (css.getPropertyValue("--pri") || "#f0a040").trim();
  g.fillStyle = "rgba(240,160,64,.22)"; g.fillRect(X(ini), topo, X(ini + dur) - X(ini), alt);
  g.strokeStyle = pri; g.lineWidth = 2; g.strokeRect(X(ini) + 1, topo + 1, X(ini + dur) - X(ini) - 2, alt - 2);
  // frases dentro do trecho e acentos fortes
  g.fillStyle = "rgba(255,255,255,.35)";
  for (const f of m.frases) if (f > ini && f < ini + dur) g.fillRect(X(f), topo + alt - 8, 1, 8);
  for (const [a, f] of m.acentos) if (f >= 0.5) { g.fillStyle = `rgba(123,92,255,${0.4 + 0.6 * f})`; g.fillRect(X(a) - 1, topo, 2, 5); }
  if (m.drop != null && !onda.arrastando) { g.fillStyle = "#7b5cff"; g.fillRect(X(m.drop) - 1, topo, 3, alt); }
  if (tocando != null) { g.fillStyle = "#fff"; g.fillRect(X(tocando), topo, 2, alt); }
  const auto = $("#m-inicio_musica").value === "";
  $("#m-trecho").textContent = `trecho ${fmtT(m.inicio)}–${fmtT(m.fim)} (${(m.fim - m.inicio).toFixed(1)} s${auto ? ", escolhido sozinho" : ""}) · ${m.descricao}`;
}
function opcoesPlano() {
  const o = { musica: $("#m-musica").value.trim(), duracao: $("#m-duracao").value,
    plano_min: $("#m-plano_min").value, plano_max: $("#m-plano_max").value, ordem: $("#m-ordem").value, repetir: $("#m-repetir").checked,
    speed_ramp: $("#m-speed_ramp").checked, normalizar: $("#m-normalizar").checked,
    fps: $("#m-fps").value, conform: $("#m-conform").checked, camera_lenta: $("#m-camera_lenta").checked,
    zoom_lento: $("#m-zoom_lento").checked, trios: aceitaTrios(E.formato) ? +$("#m-trios").value : 0 };
  const ini = $("#m-inicio_musica").value; if (ini !== "") o.inicio_musica = ini;
  return o;
}
function opcoesRender() {
  const o = { ...opcoesCor(), titulo: $("#m-titulo").value.trim(), subtitulo: $("#m-subtitulo").value.trim(),
    sem_fade: $("#m-sem_fade").checked, do_storyboard: true, recorte: E.recorte,
    modelo_titulo: $("#m-modelo_titulo").value,
    marca: $("#m-marca").checked && !$("#m-marca").disabled, vinheta: $("#m-vinheta").checked && !$("#m-vinheta").disabled,
    capa_linha: $("#m-capa_linha").checked, final_tracado: finalTracado() };
  if (recortado(E.formato)) o.destino = E.formato;
  else o.resolucao = E.formato === "youtube1080" ? "1080" : "4k";
  return o;
}
const comandoFormato = () => recortado(E.formato) ? "reels" : "youtube";

// Os campos mostram o storyboard aberto: ao abrir um voo, formato ou recorte, eles assumem as opções com que o
// storyboard salvo foi montado; sem storyboard, voltam ao estilo do voo.
const chaveSb = () => [E.pasta, E.formato, E.recorte, E.sb?.plano?.planejado_em || ""].join("|");
function preencherOpcoes() {
  const p = E.sb?.plano;
  if (E.sbChave === chaveSb()) return;
  if (p) {
    const o = p.opcoes || {}, ped = p.pedido || {};
    $("#m-musica").value = p.musica;
    $("#m-inicio_musica").value = ped.inicio_musica ?? "";
    $("#m-duracao").value = ped.duracao ?? p.duracao;
    $("#m-plano_min").value = p.plano_min; $("#m-plano_max").value = p.plano_max;
    $("#m-ordem").value = p.ordem_takes || "musica";
    $("#m-speed_ramp").checked = (o.rampa ?? 1) > 1;
    $("#m-repetir").checked = !!o.repetir;
    $("#m-normalizar").checked = o.normalizar ?? true;
    if (o.fps !== undefined) {  // planos de antes da Fase D não guardavam estas opções
      $("#m-fps").value = o.fps; $("#m-conform").checked = !!o.conform; $("#m-camera_lenta").checked = !!o.camera_lenta;
    }
    if (o.zoom_lento !== undefined) $("#m-zoom_lento").checked = o.zoom_lento;   // …nem esta os de antes da Etapa 5
    if (aceitaTrios(p.formato)) $("#m-trios").value = o.trios ?? 0;
    E.camposDoSb = true;
  } else if (E.camposDoSb) {  // os campos ainda mostram outro storyboard: voltam ao estilo do voo
    const proj = E.voo?.projeto || {};
    $("#m-musica").value = proj.musica ?? guardado("m-musica", "");
    $("#m-inicio_musica").value = proj.inicio_musica ?? "";
    $("#m-normalizar").checked = true;
    porEstilo(estiloDoVoo());
    E.camposDoSb = false;
  }
  $("#o-duracao").textContent = $("#m-duracao").value;
  ajustarPlanos(); analisarMusica(); infoRecorte();
  E.sbChave = chaveSb(); E.sbOpcoes = JSON.stringify(opcoesPlano());
}
// as opções mudaram depois de montar o storyboard (música, duração, planos…)?
const desatualizado = () => !!E.sb?.plano && E.sbOpcoes !== JSON.stringify(opcoesPlano());
function marcarDesatualizado() { if (E.sb?.plano) renderStoryboard(); }

// "Mais opções" lembra se ficou aberto e resume o que está escolhido
{
  const g = $("#g-mais");
  g.open = guardado("grupo:g-mais", false);
  g.addEventListener("toggle", () => guardar("grupo:g-mais", g.open));
}
function resumoGrupos() {
  const ligado = id => $(id).checked && !$(id).disabled, virg = v => String(v).replace(".", ",");
  const partes = [`planos de ${virg($("#m-plano_min").value)} a ${virg($("#m-plano_max").value)} s`, `${$("#m-fps").value} fps`,
    ligado("#m-conform") ? "conform" : "", ligado("#m-speed_ramp") ? "speed ramp" : "", ligado("#m-zoom_lento") ? "" : "sem zoom lento",
    aceitaTrios(E.formato) && +$("#m-trios").value ? `3 takes juntos em ${$("#m-trios").value}` : "",
    { lugar: "por lugar", voo: "ordem do voo" }[$("#m-ordem").value] || "", ligado("#m-repetir") ? "repete cenas" : "",
    ligado("#m-marca") ? "marca" : "", ligado("#m-vinheta") ? "vinheta" : "",
    recortado(E.formato) && ligado("#m-capa_linha") ? "capa com a linha" : "",
    ligado("#m-final_tracado") ? "termina com o traçado" : ""];
  $("#g-mais-resumo").textContent = "· " + partes.filter(Boolean).join(" · ");
  pv("mostrarEstilo");
}
$("#aba-montar").addEventListener("change", resumoGrupos);

// ------------------------------------------------------------------ storyboard
async function carregarStoryboard() {
  if (!E.pasta || !E.voo?.triagem) { E.sb = null; preencherOpcoes(); renderStoryboard(); return; }
  const chave = [E.pasta, E.formato, E.recorte].join("|");
  let sb = null;
  try { sb = await api(`/api/plano?pasta=${enc(E.pasta)}&formato=${E.formato}&recorte=${enc(E.recorte)}`); }
  catch (e) { aviso(e.message); }
  if (chave !== [E.pasta, E.formato, E.recorte].join("|")) return;  // trocou de formato/recorte enquanto carregava
  E.sb = sb;
  preencherOpcoes();
  renderStoryboard();
}
const ocupado = { v: false };
// `sel`: o plano que fica selecionado depois; `url`: desfazer e refazer usam a deles (sem `acao`); `calmo`: a tela não
// escurece nem trava enquanto grava
async function editarPlano(corpo, msg, { sel = 0, url = "/api/plano/editar", calmo = false } = {}) {
  if (corpo.acao && corpo.acao !== "trecho") await pv("edDescarregar");   // o trecho que ainda não foi guardado
  if (corpo.acao !== "cor") await pv("ccGuardar");                        // …e a cor da cena
  if (corpo.acao !== "legenda") await pv("lgEsperar");                    // …e a legenda que está sendo gravada
  if (ocupado.v) return;
  if (corpo.n && typeof PV !== "undefined" && !PV.alvo) PV.alvo = { n: corpo.para || corpo.n, nele: ["zoom", "nivelar", "cor", "legenda", "juntar", "separar", "faixas", "ilusao", "ilusao_ajuste"].includes(corpo.acao), legenda: corpo.acao === "legenda" };
  ocupado.v = true; if (!calmo) $("#storyboard").classList.add("ocupado");
  try {
    const r = await api(url, { pasta: E.pasta, formato: E.formato, recorte: E.recorte, ...corpo });
    E.sb = r;
    if (corpo.acao) E.sbChave = chaveSb();  // outra versão do mesmo storyboard: os campos ficam como estão
    else preencherOpcoes();                 // desfez um "montar": voltam as opções daquele storyboard
    if (typeof PV !== "undefined") {
      if (sel) { PV.sel = Math.min(sel, r.plano.planos.length); PV.alvo = { n: PV.sel }; }
      else if (corpo.acao === "mover" && PV.sel === corpo.n) PV.sel = corpo.para;
    }
    renderStoryboard();
    if (msg) aviso(typeof msg === "function" ? msg(r) : msg, "info", typeof msg === "function" ? 6000 : 3000);
    return r;
  } catch (e) {
    aviso(e.message);
    if (corpo.acao === "trecho") renderStoryboard();   // a tela já mostrava o trecho recusado
  } finally { ocupado.v = false; $("#storyboard").classList.remove("ocupado"); }
}
async function montarStoryboard(nova = false) {
  if (!exigeTriagem()) return false;
  const o = opcoesPlano();
  if (!o.musica) { aviso("Escolha a música."); return false; }
  await pv("ccGuardar"); await pv("lgEsperar");
  if (ocupado.v) return false;
  ocupado.v = true; $("#storyboard").classList.add("ocupado");
  $("#sb-resumo").textContent = "montando o storyboard…";
  try {
    E.sb = await api("/api/plano/montar", { pasta: E.pasta, formato: E.formato, recorte: E.recorte, opcoes: o, nova });
    E.sbChave = chaveSb(); E.sbOpcoes = JSON.stringify(o); E.camposDoSb = true;
    renderStoryboard();
    return true;
  } catch (e) { aviso(e.message); renderStoryboard(); return false; }
  finally { ocupado.v = false; $("#storyboard").classList.remove("ocupado"); }
}
// faltaram cenas para a duração pedida: diz o que foi feito e oferece a outra saída
function avisoDuracao(p) {
  const el = $("#sb-duracao"), pedido = p?.pedido?.duracao, sem = p?.sem_repetir_s;
  el.hidden = true;
  if (!p || p.editado) return;  // depois de mexer à mão, quem avisa é a conferência
  if (p.encurtado) {
    el.innerHTML = `O vídeo ficou com <b>${fmtS(p.duracao)}</b>, e não ${fmtS(pedido)}: faltam cenas para não repetir nenhuma.
      <button class="sec mini">Repetir cenas e fazer os ${fmtS(pedido)}</button>`;
    $("button", el).onclick = () => { $("#m-repetir").checked = true; montarStoryboard(); };
  } else if (sem) {
    el.innerHTML = `Com esta duração alguma ${p.opcoes?.repetir ? "cena" : "vista"} se repete. Até <b>${fmtS(sem)}</b> dá para montar sem repetir.
      <button class="sec mini">Montar com ${fmtS(sem)}</button>`;
    $("button", el).onclick = () => {
      const d = $("#m-duracao"); d.value = Math.round(sem); $("#o-duracao").textContent = d.value;
      $("#m-repetir").checked = false; analisarMusica(); montarStoryboard();
    };
  } else if (!p.opcoes?.repetir && new Set(p.planos.map(x => x.cena)).size < p.planos.length) {
    el.textContent = "Faltam cenas até para o vídeo mais curto deste formato: algumas se repetem. Ponha mais cenas na triagem" + (p.recorte ? " ou no recorte." : ".");
  } else return;
  el.hidden = false;
}
// a legenda do plano ou, sem ela, onde o vídeo muda de lugar (bom ponto para uma)
const linhaLegenda = (pl, v) => pl.legenda
  ? `<div class="sb-leg" title="legenda deste plano">${pl.legenda.tipo === "frase" ? "❝" : "◉"} ${esc(pl.legenda.texto)}</div>`
  : v.mudou_lugar ? '<div class="mudo" title="pelo GPS: bom ponto para uma legenda com o nome">◉ muda de lugar aqui</div>' : "";
// o que a tela sabe de cada take do plano: um só, ou os três de uma cena com 3 takes juntos
const takesVistos = v => v?.faixas || [v || {}];
const nomesTrio = pl => [pl.faixas[0].cena, pl.cena, pl.faixas[1].cena].join(" + ");
const PAPEIS = { gancho: "abre o vídeo: a cena de mais impacto", drop: "entra no salto de energia da música",
  final: "fecha o vídeo: cena calma, de preferência se afastando, subindo ou vista de cima" };
function renderStoryboard() {
  const box = $("#sb-planos"), p = E.sb?.plano;
  $("#bt-regerar").disabled = $("#bt-previa").disabled = !p;
  pv("edHistorico");
  if (!p) {
    avisoDuracao(null);
    $("#sb-resumo").textContent = "";
    vazio(box, E.voo?.triagem ? (recorteAtual() ? `Storyboard do recorte <b>✂ ${esc(recorteAtual().nome)}</b>: ` : "")
      + "Clique em <b>Montar storyboard</b> para ver o plano antes de renderizar (leva segundos)."
      : "Rode a triagem primeiro.");
    $("#sb-previa").innerHTML = "";
    pv("pvFechar");
    resumoGrupos();
    return;
  }
  const trav = p.planos.filter(x => x.travado).length;
  const proibidos = (E.sb.visual || []).filter(v => takesVistos(v).some(x => x.nunca)).length;
  const velho = desatualizado();
  const rampas = p.planos.filter(x => x.rampa > 1).length, zooms = p.planos.filter(x => x.zoom).length;
  const cores = (E.sb.visual || []).filter(v => takesVistos(v).some(x => x.cor)).length, trios = p.planos.filter(x => x.faixas && !x.ilusao).length, ilusoes = p.planos.filter(x => x.ilusao).length;
  $("#sb-resumo").innerHTML = (p.recorte ? `<span class="rec">✂ ${esc(p.recorte_nome || p.recorte)}</span> · ` : "")
    + `${esc(p.musica.split("\\").pop())} · ${fmtS(p.duracao)} · ${p.planos.length} planos · versão ${p.versao_montagem}`
    + (p.trecho?.descricao ? ` · <span title="onde o trecho da música começa e termina">${esc(p.trecho.descricao)}</span>` : "")
    + (rampas ? ` · speed ramp em ${rampas} plano${rampas > 1 ? "s" : ""}`
      : (p.opcoes?.rampa ?? 1) > 1 ? ` · <span title="a rampa só entra nas cenas mais calmas do voo, com material de sobra">speed ramp: nenhuma cena serviu</span>` : "")
    + (zooms ? ` · <span title="aproximação leve nos planos quase parados; mude no painel de cada plano">zoom lento em ${zooms}</span>` : "")
    + (trios ? ` · <span title="a tela dividida em três, cada faixa com um take">3 takes juntos em ${trios}</span>` : "")
    + (ilusoes ? ` · ilusão em ${ilusoes}` : "")
    + (cores ? ` · <span title="cenas com ajuste de cor, look ou força próprios; mude no painel de cada plano">cor própria em ${cores}</span>` : "")
    + (trav ? ` · ${trav} travado${trav > 1 ? "s" : ""}` : "") + (p.editado ? " · editado à mão" : "")
    + (p.final ? ` · <span class="ok">gerado</span>` : "")
    + (proibidos ? ` · <span class="alerta" title="cenas marcadas ⛔ na triagem depois de montar: selecione o plano e troque a cena">${proibidos} plano${proibidos > 1 ? "s" : ""} com cena ⛔</span>` : "")
    + (velho ? ` · <span class="alerta" title="as opções acima mudaram depois de montar">opções mudaram — monte de novo para aplicar</span>` : "");
  avisoDuracao(p);
  const vert = recortado(p.formato), fi = infoFmt(p.formato);
  const frac = (fi.largura / fi.altura) / (16 / 9);  // largura do recorte (9:16, 4:5, 1:1) num quadro 16:9
  box.className = "sb-planos " + (vert ? "vert" : "horiz");
  box.style.setProperty("--asp", vert ? `${fi.largura} / ${fi.altura}` : "16 / 9");
  box.innerHTML = "";
  p.planos.forEach((pl, k) => {
    const v = E.sb.visual?.[k] || {}, vs = takesVistos(v), trio = !!v.faixas && !pl.ilusao;
    const sumiu = vs.some(x => x.sumiu), nunca = vs.some(x => x.nunca), cor = vs.find(x => x.cor)?.cor;
    const el = document.createElement("div");
    el.className = "sb-plano" + (pl.travado ? " travado" : "") + (sumiu ? " sumiu" : "") + (nunca ? " nunca" : "");
    el.dataset.n = pl.n;
    let pos = "50%", tam = "cover";
    if (vert && pl.orientacao === "horizontal" && !v.girar) { tam = "auto 100%"; pos = `${v.x == null ? 50 : Math.min(100, Math.max(0, (v.x - frac / 2) / (1 - frac) * 100))}% 50%`; }
    const mini = v.img ? girada(arq(v.img), v.girar) : "";
    if (pl.ilusao) { tam = "cover"; pos = "50%"; }
    el.innerHTML = `
      <div class="sb-img" ${trio ? `>${tresImagens(vs.map(x => x.img ? girada(arq(x.img), x.girar) : ""), vs.map(x => x.y))}`
        : `style="background-image:${pl.ilusao ? pv("ilFundo", pl.n, mini) : `url('${mini}')`};background-size:${tam};background-position:${pos}">`}
        <span class="tag">${String(pl.n).padStart(2, "0")}</span>
        ${(pl.papel || (k === 0 ? "gancho" : "")) ? `<span class="papel ${pl.papel || "gancho"}" title="${PAPEIS[pl.papel || "gancho"] || ""}">${pl.papel || "gancho"}</span>` : ""}
        ${(pl.fator ?? 1) < 0.999 ? `<span class="lenta" title="câmera lenta">${(+pl.fator).toFixed(2).replace(".", ",")}x</span>` : ""}
        ${vs.some(x => x.estrela) ? '<span class="sb-estrela" title="★ obrigatória">★</span>' : ""}
        ${pl.travado ? '<span class="sb-cad" title="travado">🔒</span>' : ""}
        ${nunca ? '<span class="sb-nunca" title="cena marcada ⛔ nunca usar: troque este plano">⛔</span>' : ""}
      </div>
      <div class="sb-info">${trio ? `<b>3 takes</b> <span class="mudo">${nomesTrio(pl)}</span>`
        : pl.ilusao ? `<b>${ilNome(pl.ilusao)}</b> <span class="mudo">${ilCenas(pl)}</span>`
        : `<b>${pl.cena}</b> <span class="mudo">${esc(v.curto || curto(pl.arquivo))}${v.manobra ? " · " + esc(v.manobra) : ""}</span>`}
        <div class="mudo">${fmtS(pl.dur_saida)}${trio || pl.ilusao ? "" : ` · nota ${(+pl.nota).toFixed(1)}`}${pl.rampa > 1 ? " · rampa" : ""}${pl.zoom ? " · zoom" : ""}${pl.giro || pl.faixas?.some(q => q.giro) ? " · nivelado" : ""}${vs.some(x => x.girar) ? ` · <span title="a câmera olhou reto para baixo: entra girado 90°, inteiro${vert ? ", em vez de recortado" : ""} (Enquadrar… muda)">girado</span>` : ""}${cor ? ` · <span title="${esc(pv("ccResumo", cor) || "")}">cor própria</span>` : ""}${sumiu ? " · cena saiu da triagem" : ""}${nunca ? " · marcada ⛔" : ""}${vs.some(x => x.fora) ? ` · <span class="alerta" title="cena vertical que você mandou não girar (Enquadrar…): no 16:9 ela sairia recortada">não entra no 16:9: troque</span>` : ""}</div>${linhaLegenda(pl, v)}</div>`;
    arrastavel(el, $(".sb-img", el), pl.n, () => { pv("pvSelecionar", pl.n); pv("pvIrPlano", pl.n); });
    if (typeof PV !== "undefined") el.classList.toggle("sel", PV.sel === pl.n);
    box.appendChild(el);
  });
  const pr = E.sb.previa;
  $("#sb-previa").innerHTML = pr ? `<details class="sb-previa"><summary class="mudo">Prévia em arquivo (540p) · ${new Date(pr.mtime * 1000).toLocaleTimeString()}</summary>
    ${comZonas(`<video class="${vert ? "v916p" : "v169p"}" src="${arq(pr.rel, pr.mtime)}" controls preload="none"></video>`, p.formato)}</details>` : "";
  ligarZonas($("#sb-previa"));
  resumoGrupos();
  pv("pvAtualizar");
  if (typeof PV !== "undefined" && PV.sel) pv("pvSelecionar", PV.sel);
}
// zonas seguras do Reels/Shorts por cima do vídeo (só 9:16): topo, base e coluna de botões
function comZonas(html, formato) {
  if (formato !== "reels") return html;
  const z = E.inicio?.zona_916 || { topo: 0.14, base: 0.35, lados: 0.06, botoes: 0.15 };
  const on = guardado("zonas", true);
  return `<div class="com-zonas${on ? " on" : ""}">${html}<div class="zonas" aria-hidden="true">
    <div class="z topo" style="height:${z.topo * 100}%"></div><div class="z base" style="height:${z.base * 100}%"></div>
    <div class="z botoes" style="width:${z.botoes * 100}%;top:45%;bottom:${z.base * 100}%"></div></div></div>`;
}
function ligarZonas(el) {
  $$(".ver-zonas", el).forEach(cb => cb.onchange = () => {
    guardar("zonas", cb.checked);
    $$(".com-zonas", el).forEach(z => z.classList.toggle("on", cb.checked));
  });
}
// arrastar um plano pela imagem e soltar sobre outro: ele vai para aquela posição (eventos de ponteiro:
// mouse e toque; um clique simples não arrasta)
function arrastavel(el, alca, n, aoClicar) {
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
    const clicou = !!ini && !arrastou && ev.type === "pointerup";
    ini = alvo = null;
    if (para && para !== n) editarPlano({ acao: "mover", n, para });
    else if (clicou && aoClicar) aoClicar();
  };
}
// mantém a aba Triagem igual ao que o servidor gravou depois de marcar ⛔ pelo storyboard
function sincronizarCena(cena, resumo) {
  const c = E.voo?.triagem?.cenas?.find(x => x.id === cena.id);
  if (!c) return;
  Object.assign(c, cena);
  E.voo.triagem.resumo = resumo;
  $(`#grade-triagem .cena[data-id="${c.id}"]`)?.atualizar?.();
  resumoTriagem(resumo); aplicarFiltro(); infoVoo();
}
async function proibirDoPlano(pl) {
  const r = await editarPlano({ acao: "nunca", n: pl.n, faixa: pl.faixa }, r => {
    const t = r.trocas.map(x => `plano ${String(x.n).padStart(2, "0")} → ${x.cena || "nenhuma cena coube, troque à mão"}`);
    return `${pl.cena} marcada ⛔: não entra mais em nenhuma geração (libere na Triagem). ${t.join(", ")}.`;
  });
  if (r?.triagem) sincronizarCena(r.triagem.cena, r.triagem.resumo);
}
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
  await pv("edDescarregar"); await pv("ccGuardar"); await pv("lgEsperar");   // o que você acabou de mexer e ainda não foi gravado
  const p = E.sb?.plano;
  if (!p) return montarStoryboard(false);
  if (!desatualizado()) return true;
  if (!p.editado && !p.planos.some(x => x.travado)) {
    aviso("As opções mudaram: montando o storyboard de novo antes de gerar.", "info", 5000);
    return montarStoryboard(false);
  }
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
function montarTakes() {
  $("#k-qualidade").value = guardado("k-qualidade", "original");
  $("#k-formato").value = guardado("k-formato", "original");
  for (const k of ["qualidade", "formato"]) $("#k-" + k).onchange = e => { guardar("k-" + k, e.target.value); infoTakes(); };
  for (const k of ["nome", "destino"]) $("#k-" + k).addEventListener("change", () => {
    salvarProjeto({ takes: { nome: $("#k-nome").value.trim(), destino: $("#k-destino").value.trim() } });
    infoTakes();
  });
}
// o que a exportação vai fazer e ocupar, antes de começar
async function infoTakes() {
  const q = $("#k-qualidade").value, original = q === "original", el = $("#k-info");
  const vert = $('#k-formato option[value="vertical"]');  // recortar exige recodificar
  vert.disabled = original;
  if (original && $("#k-formato").value === "vertical") $("#k-formato").value = "original";
  $("#l-k-normalizar").hidden = original;
  if (!E.voo?.triagem) { el.textContent = ""; $("#k-nome").placeholder = ""; return; }
  const pedido = infoTakes.n = (infoTakes.n || 0) + 1, destino = $("#k-destino").value.trim();
  try {
    const r = await api(`/api/takes?pasta=${enc(E.pasta)}&qualidade=${q}&formato=${$("#k-formato").value}&recorte=${enc(E.recorte)}&destino=${enc(destino)}`);
    if (pedido !== infoTakes.n) return;
    $("#k-nome").placeholder = r.nome;
    $("#bt-abrir-takes").disabled = !r.ja_exportou;
    const gb = x => String(x).replace(".", ",");
    el.innerHTML = `${r.takes} take${r.takes > 1 ? "s" : ""} · ${fmtMin(r.duracao_s)} · ~${gb(r.gb)} GB · ${gb(r.livre_gb)} GB livres no disco de destino`
      + (r.gb > r.livre_gb - r.reserva_gb ? ` · <span class="alerta">não cabe: escolha outra pasta em "Salvar em", outra qualidade, ou um recorte com menos cenas</span>` : "")
      + (r.sem_video ? ` · <span class="alerta">${r.sem_video} vídeo${r.sem_video > 1 ? "s não estão" : " não está"} mais na pasta do voo: as cenas ficam de fora</span>` : "")
      + `<br>${original ? "Look, LUT, ajustes de cor e recorte 9:16 não entram." : `Cor: ${esc($("#cor-nome").textContent)}.`}`
      + (original && $("#k-formato").value === "horizontal" ? " Os verticais com a câmera para baixo só entram girados em 4K ou 1080p." : "");
  } catch (e) { if (pedido === infoTakes.n) el.textContent = e.message; }
}
$("#bt-takes").onclick = async () => {
  if (!exigeTriagem()) return;
  await pv("ccGuardar");
  const q = $("#k-qualidade").value;
  rodar("takes", { ...(q === "original" ? {} : opcoesCor()), formato: $("#k-formato").value, qualidade: q,
    normalizar: $("#k-normalizar").checked, recorte: E.recorte, nome: $("#k-nome").value.trim(),
    destino: $("#k-destino").value.trim() }, infoTakes);
};
$("#bt-abrir-takes").onclick = () => abrir("takes");

// ------------------------------------------------------------------ vídeos prontos
E.capasAbertas = new Set();  // vídeos com a capa à mostra
E.marcados = [];  // nomes dos vídeos marcados para comparar (no máximo 2)
const fpsTexto = fps => { const [a, b] = String(fps).split("/").map(Number); return (a / (b || 1)).toFixed(3).replace(/\.?0+$/, "").replace(".", ","); };
function blocoFinal(f, grande = false) {
  const fmt = f.formato || fmtDoNome(f.nome) || "", vert = recortado(fmt);
  const meta = f.formato ? [f.recorte ? `<span class="rec">✂ ${esc(f.recorte)}</span>` : "", f.formato, esc(f.musica), `versão ${f.versao}`, f.duracao ? fmtS(f.duracao) : "",
    f.planos ? `${f.planos} planos` : "", f.fps && f.fps !== "30000/1001" ? `${fpsTexto(f.fps)} fps` : ""].filter(Boolean).join(" · ") : "";
  const marcado = E.marcados.includes(f.nome);
  return `<div class="final${marcado ? " marcado" : ""}${f.postado ? " postado" : ""}" data-nome="${esc(f.nome)}" ${grande ? `style="max-width:${vert ? 420 : 960}px"` : ""}>
    ${comZonas(`<video src="${arq(f.rel, f.mtime)}" ${f.capa ? `poster="${arq(f.capa, f.capa_mtime)}"` : ""} controls preload="metadata"></video>`, grande ? fmt : "")}
    <div class="info"><span><b>${esc(f.nome)}</b><br><span class="mudo">${f.mb} MB${f.renderizado_em ? " · " + new Date(f.renderizado_em).toLocaleString() : ""}</span></span>
      ${grande && fmt === "reels" ? `<label class="inline zonas-ctl"><input type="checkbox" class="ver-zonas" ${guardado("zonas", true) ? "checked" : ""}> zonas seguras</label>` : ""}</div>
    ${meta || f.postado ? `<div class="meta">${meta}${f.postado ? ` · <span class="postado">★ postado em ${new Date(f.postado).toLocaleDateString()}</span>` : ""}
      ${f.trecho ? `<br>${esc(f.trecho)}` : ""}</div>` : ""}
    ${conferido(f)}
    ${f.capa && vert ? `<details class="capa-det" ${E.capasAbertas.has(f.nome) ? "open" : ""}><summary>capa${fmt === "reels" ? " · como fica na grade do perfil (3:4)" : ""}</summary>
      ${f.capa_linha === undefined ? "" : `<div class="capa-ctl"><label class="check"><input type="checkbox" data-capa-linha ${f.capa_linha ? "checked" : ""}> Linha azul</label>
        ${f.capa_linha ? `<input data-capa-nome maxlength="60" value="${esc(f.capa_nome)}" placeholder="nome do lugar" title="o que vai escrito embaixo da linha">` : ""}</div>`}
      <div class="capa-box${fmt === "reels" ? " grade34" : ""}${f.capa_linha ? " clicavel" : ""}"><img src="${arq(f.capa, f.capa_mtime)}" alt="capa" loading="lazy"><div class="corte"></div></div>
      ${f.capa_linha ? `<div class="mudo">Clique na capa onde a volta da linha deve ficar.</div>` : ""}</details>` : ""}
    <div class="acoes">
      ${grande ? "" : `<label><input type="checkbox" data-marcar ${marcado ? "checked" : ""}> comparar</label>`}
      ${f.formato ? `<button class="sec mini${f.postado ? " ativo" : ""}" data-postado title="${f.postado ? "desmarcar" : "marcar como postado: os próximos vídeos deste voo preferem outras cenas"}">★ postado</button>` : ""}
      <button class="sec mini" data-abrir="${esc(f.rel)}">mostrar na pasta</button>
      ${grande ? "" : `<button class="perigo mini" data-apagar title="apaga o vídeo, a capa e os planos desta versão">apagar</button>`}
    </div></div>`;
}
// conferência depois de gerar (dronetools/revisao.depois): duração, quadros, volume, pico, preto, congelado
function conferido(f) {
  const c = f.conferencia;
  if (!c?.length) return "";
  const ruins = c.filter(x => x.ok === false);
  const resumo = c.filter(x => ["volume", "pico"].includes(x.tipo)).map(x => x.texto).join(" · ");
  return `<div class="conferido ${ruins.length ? "ruim" : "ok"}" title="${esc(c.map(x => (x.ok === false ? "⚠ " : "✓ ") + x.texto).join("\n"))}">`
    + (ruins.length ? `⚠ ${ruins.map(x => esc(x.texto)).join(" · ")}` : `✓ conferido${resumo ? ` · ${esc(resumo)}` : ""}`) + "</div>";
}
function ligarBotoesFinais(el) {
  ligarZonas(el);
  $$("[data-abrir]", el).forEach(b => b.onclick = () => abrir(b.dataset.abrir));
  $$(".final", el).forEach(card => {
    const nome = card.dataset.nome, f = (E.voo?.finais || []).find(x => x.nome === nome);
    if (!f) return;
    const pb = $("[data-postado]", card); if (pb) pb.onclick = () => marcarPostado(f);
    const ap = $("[data-apagar]", card); if (ap) ap.onclick = () => apagarFinal(f);
    const det = $(".capa-det", card);
    if (det) det.ontoggle = () => E.capasAbertas[det.open ? "add" : "delete"](nome);
    const cl = $("[data-capa-linha]", card); if (cl) cl.onchange = () => trocarCapa(card, f, { linha: cl.checked });
    const cn = $("[data-capa-nome]", card); if (cn) cn.onchange = () => trocarCapa(card, f, { linha: true, texto: cn.value });
    const cb = $(".capa-box.clicavel img", card);
    if (cb) cb.onclick = ev => { const r = cb.getBoundingClientRect(); trocarCapa(card, f, { linha: true, x: (ev.clientX - r.left) / r.width, y: (ev.clientY - r.top) / r.height }); };
    const mc = $("[data-marcar]", card); if (mc) mc.onchange = () => marcarComparar(nome, mc.checked);
  });
}
function renderFinais() {
  const box = $("#lista-finais");
  const fs = E.voo?.finais || [];
  E.marcados = E.marcados.filter(n => fs.some(f => f.nome === n));
  $("#f-sel").textContent = E.marcados.length ? `${E.marcados.length} de 2 marcados para comparar` : "";
  $("#bt-comparar").disabled = $("#bt-cego").disabled = E.marcados.length !== 2;
  if (!fs.length) { vazio(box, "Nenhum vídeo gerado ainda. Vá em <b>Gerar vídeo</b>."); return; }
  box.innerHTML = fs.map(f => blocoFinal(f)).join("");
  ligarBotoesFinais(box);
}
function marcarComparar(nome, sim) {
  E.marcados = E.marcados.filter(n => n !== nome);
  if (sim) E.marcados.push(nome);
  if (E.marcados.length > 2) E.marcados.shift();  // marca o 3º: sai o mais antigo
  renderFinais();
}
// a capa é refeita na hora, sem gerar o vídeo de novo
async function trocarCapa(card, f, mudanca) {
  const box = $(".capa-box", card), pasta = E.pasta;
  if (box.classList.contains("fazendo")) return;
  box.classList.add("fazendo");
  try {
    const r = await api("/api/final/capa", { pasta, nome: f.nome, ...mudanca });
    if (E.pasta !== pasta) return;
    E.voo.finais = r.finais;
  } catch (e) { aviso(e.message); }
  const agora = (E.voo?.finais || []).find(x => x.nome === f.nome);
  if (!agora) return;
  // só a parte da capa, com a imagem já carregada: a página não pula e o vídeo que toca não para
  const img = new Image(); img.src = arq(agora.capa, agora.capa_mtime); img.alt = "capa";
  await img.decode().catch(() => {});
  if (!card.isConnected) return;
  const novo = document.createElement("div");
  novo.innerHTML = blocoFinal(agora);
  $(".capa-box img", novo).replaceWith(img);
  $(".capa-det", card).replaceWith($(".capa-det", novo));
  $("video", card).poster = img.src;
  ligarBotoesFinais(card.parentElement);
}
async function marcarPostado(f) {
  try {
    const r = await api("/api/final/postado", { pasta: E.pasta, nome: f.nome, postado: !f.postado });
    E.voo.finais = r.finais; renderFinais();
    aviso(f.postado ? "Desmarcado." : "Marcado como postado: os próximos vídeos deste voo vão preferir outras cenas.", "info", 3500);
  } catch (e) { aviso(e.message); }
}
async function apagarFinal(f) {
  if (!confirm(`Apagar "${f.nome}"?\nSaem o vídeo, a capa e o storyboard que gerou esta versão. Não dá para desfazer.`)) return;
  try {
    const r = await api("/api/final/apagar", { pasta: E.pasta, nome: f.nome });
    E.voo.finais = r.finais; renderFinais();
    aviso(`Apagado (${r.liberado_mb} MB liberados).`, "info", 3500);
  } catch (e) { aviso(e.message); }
}
// comparar lado a lado (ou às cegas): os dois tocam juntos; o som vem de um lado só
function comparar(cego) {
  const fs = E.marcados.map(n => E.voo.finais.find(f => f.nome === n)).filter(Boolean);
  if (fs.length !== 2) { aviso("Marque dois vídeos para comparar."); return; }
  if (cego && Math.random() < 0.5) fs.reverse();
  const box = $("#comparacao");
  box.classList.remove("oculto");
  box.innerHTML = `<div class="comp-topo"><b>${cego ? "Teste cego" : "Lado a lado"}</b>
      <span class="mudo">${cego ? "qual dos dois você postaria? (a ordem foi sorteada)" : ""}</span><span class="espaco"></span>
      <button class="sec mini" id="comp-play">▶ tocar os dois</button>
      <label class="inline">som de <select id="comp-som"><option value="0">A</option><option value="1">B</option></select></label>
      <button class="sec mini" id="comp-fechar">✕</button></div>
    <div class="comp-lados">${fs.map((f, i) => `<div class="comp-lado" data-i="${i}">
      <span class="rot">${"AB"[i]}</span>
      <video src="${arq(f.rel, f.mtime)}" preload="auto" playsinline ${i ? "muted" : ""}></video>
      <span class="nome">${cego ? "?" : esc(f.nome)}</span>
      ${cego ? `<button class="pri mini" data-prefiro="${i}">Prefiro ${"AB"[i]}</button>` : ""}</div>`).join("")}</div>`;
  const vs = $$("video", box);
  $("#comp-fechar").onclick = () => { vs.forEach(v => v.pause()); box.classList.add("oculto"); box.innerHTML = ""; };
  $("#comp-som").onchange = e => vs.forEach((v, i) => v.muted = i !== +e.target.value);
  $("#comp-play").onclick = () => {
    if (!vs[0].paused) { vs.forEach(v => v.pause()); $("#comp-play").textContent = "▶ tocar os dois"; return; }
    vs.forEach(v => { v.currentTime = 0; v.play().catch(() => {}); });
    $("#comp-play").textContent = "■ parar";
  };
  vs[0].ontimeupdate = () => { if (!vs[1].paused && Math.abs(vs[1].currentTime - vs[0].currentTime) > 0.2 && vs[1].currentTime < vs[1].duration) vs[1].currentTime = vs[0].currentTime; };
  vs[0].onended = () => { $("#comp-play").textContent = "▶ tocar os dois"; };
  $$("[data-prefiro]", box).forEach(b => b.onclick = async () => {
    const i = +b.dataset.prefiro;
    try { await api("/api/ab", { pasta: E.pasta, preferido: fs[i].nome, outro: fs[1 - i].nome }); }
    catch (e) { aviso(e.message); return; }
    $$(".comp-lado", box).forEach((el, k) => { $(".nome", el).textContent = fs[k].nome; el.classList.toggle("vencedor", k === i); });
    $$("[data-prefiro]", box).forEach(x => x.remove());
    aviso(`Você preferiu ${"AB"[i]}: ${fs[i].nome} (anotado no gabarito).`, "info", 6000);
  });
  box.scrollIntoView({ behavior: "smooth", block: "start" });
}
$("#bt-comparar").onclick = () => comparar(false);
$("#bt-cego").onclick = () => comparar(true);
const espMarcados = () => $$("#esp-lista input:checked").map(x => x.value);
const fmtMB = mb => mb >= 1000 ? (mb / 1000).toFixed(1).replace(".", ",") + " GB" : Math.round(mb) + " MB";
let espN = 0;
const espMostra = r => $("#esp-total").textContent =
  `libera ${fmtMB(r.liberavel_mb)} · ${String(r.espaco_livre_gb).replace(".", ",")} GB livres no disco`;
async function espTotal() {  // dois itens podem dividir o mesmo arquivo: quem soma é o servidor
  const itens = espMarcados(), n = ++espN;
  $("#esp-apagar").disabled = !itens.length;
  if (!itens.length) { $("#esp-total").textContent = "marque o que apagar"; return; }
  $("#esp-total").textContent = "calculando…";
  try {
    const r = await api(`/api/espaco?pasta=${enc(E.pasta)}&itens=${itens.join(",")}`);
    if (n === espN) espMostra(r);
  } catch (e) { aviso(e.message); }
}
$("#bt-espaco").onclick = async () => {
  if (!exigeVoo()) return;
  try {
    const r = await api(`/api/espaco?pasta=${enc(E.pasta)}`);
    $("#esp-lista").innerHTML = r.itens.map(i => `<label class="${i.mb ? "" : "vazio-item"}">
      <input type="checkbox" value="${i.item}" ${i.marcado && i.mb ? "checked" : ""} ${i.mb ? "" : "disabled"}>
      <span><b>${esc(i.rotulo)}</b><small class="mudo">${esc(i.detalhe)}</small></span><b>${fmtMB(i.mb)}</b></label>`).join("");
    $$("#esp-lista input").forEach(x => x.onchange = espTotal);
    espN++;
    espMostra(r);  // esta conta já é a dos itens que vêm marcados
    $("#esp-apagar").disabled = !espMarcados().length;
    $("#espaco").showModal();
  } catch (e) { aviso(e.message); }
};
$("#esp-fechar").onclick = () => $("#espaco").close();
$("#esp-apagar").onclick = async () => {
  try {
    const s = await api("/api/espaco/liberar", { pasta: E.pasta, itens: espMarcados() });
    $("#espaco").close();
    aviso(`${fmtMB(s.liberado_mb)} liberados · ${String(s.espaco_livre_gb).replace(".", ",")} GB livres no disco.`
      + (s.presos.length ? ` Não consegui apagar ${s.presos.join(", ")}: está aberto em outro programa.` : ""), "info", 6000);
    carregarVoo();
  } catch (e) { $("#espaco").close(); aviso(e.message); }
};
$("#bt-abrir-final").onclick = () => abrir("finais");
async function abrir(rel) {
  if (!exigeVoo()) return;
  try { await api("/api/abrir", { pasta: E.pasta, rel }); } catch (e) { aviso("Ainda não existe: " + rel); }
}

// ------------------------------------------------------------------ configurações
const CF_CAMPOS = ["pasta_voos", "pasta_luts", "pasta_finais", "pasta_melhores", "fonte_titulo", "fonte_texto", "fonte_fina", "lut_dlogm",
  "marca-arquivo", "marca-posicao", "marca-tamanho", "marca-opacidade", "vinheta-abertura", "vinheta-encerramento", "vinheta-max_s"];
function montarConfig() {
  $$("[data-escolher]").forEach(b => b.onclick = async () => {
    const campo = $("#" + b.dataset.escolher);
    try {
      const r = await api("/api/escolher", { tipo: b.dataset.tipo, inicial: campo.value ? campo.value + (b.dataset.tipo === "diretorio" ? "\\x" : "") : "" });
      if (!r.caminho) return;
      campo.value = r.caminho;
      if (campo.id.startsWith("cf-")) cfMudou(); else campo.dispatchEvent(new Event("change"));
    } catch (e) { aviso(e.message); }
  });
  for (const id of CF_CAMPOS) $("#cf-" + id).addEventListener("input", cfMudou);
  $("#cf-pastas_musicas").addEventListener("input", cfMudou);
  $("#cf-clipes_limpos").addEventListener("change", cfMudou);
  $("#cf-marca-tamanho").addEventListener("input", e => $("#o-cf-tamanho").textContent = Math.round(e.target.value * 100) + "%");
  $("#cf-marca-opacidade").addEventListener("input", e => $("#o-cf-opacidade").textContent = Math.round(e.target.value * 100) + "%");
  $("#bt-cf-salvar").onclick = salvarConfig;
  $("#bt-cf-abrir").onclick = () => api("/api/abrir", { rel: "config" }).catch(e => aviso(e.message));
}
function cfMudou() { $("#cf-status").textContent = "alterações não salvas"; previaMarca(); }
async function carregarConfig() {
  try { E.cfg = await api("/api/config"); } catch (e) { aviso(e.message); return; }
  const c = E.cfg.config;
  $("#cf-arquivo").textContent = E.cfg.arquivo;
  for (const k of ["pasta_voos", "pasta_luts", "pasta_finais", "pasta_melhores", "fonte_titulo", "fonte_texto", "fonte_fina", "lut_dlogm"]) $("#cf-" + k).value = c[k] || "";
  for (const k of ["arquivo", "posicao", "tamanho", "opacidade"]) $("#cf-marca-" + k).value = c.marca[k];
  for (const k of ["abertura", "encerramento", "max_s"]) $("#cf-vinheta-" + k).value = c.vinheta[k];
  $("#cf-pastas_musicas").value = c.pastas_musicas.join("\n");
  $("#cf-clipes_limpos").checked = c.clipes_limpos;
  $("#o-cf-tamanho").textContent = Math.round(c.marca.tamanho * 100) + "%";
  $("#o-cf-opacidade").textContent = Math.round(c.marca.opacidade * 100) + "%";
  $("#cf-lut-info").textContent = E.cfg.lut_dlogm_achada ? `em uso: ${E.cfg.lut_dlogm_achada}` : "nenhuma LUT D-Log M encontrada (só precisa se filmar em D-Log M)";
  for (const k of ["abertura", "encerramento"]) {
    const f = E.cfg.vinheta_formatos[k], falta = ["9:16", "4:5", "1:1", "16:9"].filter(x => !f.includes(x));
    $(`#cf-vinheta-${k}-info`).textContent = !E.cfg.existe[k] ? ""
      : !f.length ? "a mesma em todos os formatos; para ter uma de cada, ponha ao lado dela arquivos com o final _9x16, _4x5, _1x1 e _16x9 no nome"
      : `versão própria em ${f.join(", ")}` + (falta.length ? `; em ${falta.join(", ")} vai o arquivo acima` : "");
  }
  const faltando = Object.entries(E.cfg.existe).filter(([k, ok]) => !ok && (k.startsWith("fonte") || ({ marca: c.marca.arquivo, abertura: c.vinheta.abertura, encerramento: c.vinheta.encerramento, lut_dlogm: c.lut_dlogm })[k])).map(([k]) => k);
  const pastas = Object.entries(E.cfg.pastas).filter(([, ok]) => !ok).map(([k]) => k);
  $("#cf-status").innerHTML = (faltando.length || pastas.length)
    ? `<span class="alerta">não encontrado: ${esc([...faltando, ...pastas].join(", "))}</span>` : "";
  previaMarca();
}
function previaMarca() {
  const box = $("#cf-previa"), c = E.cfg?.config;
  if (!c || !c.marca.arquivo) { box.innerHTML = ""; return; }
  const pos = $("#cf-marca-posicao").value, tam = +$("#cf-marca-tamanho").value, op = +$("#cf-marca-opacidade").value;
  const salvo = $("#cf-marca-arquivo").value === c.marca.arquivo;
  const z = E.inicio?.zona_916 || { topo: 0.14, base: 0.35, lados: 0.06, botoes: 0.15 };
  // mesma regra do vídeo (marca.geometria): no 9:16 o lado menor é a largura; logo largo cresce até 40%
  const st = [pos.startsWith("sup") ? `top:${z.topo * 100}%` : `bottom:${z.base * 100}%`,
    pos.endsWith("esq") ? `left:${z.lados * 100}%` : pos.endsWith("dir") ? `right:${(pos.startsWith("inf") ? z.botoes : z.lados) * 100}%` : "left:50%;transform:translateX(-50%)",
    `opacity:${op}`].join(";");
  const fundo = (E.voo?.triagem?.cenas || []).find(c => c.selecionada && c.orientacao === "vertical") || E.voo?.triagem?.cenas?.[0];
  box.innerHTML = salvo ? `<div class="mudo">como fica no Reels (posição e tamanho; o arquivo novo aparece depois de salvar):</div>
    <div class="cf-quadro">${fundo?.miniatura ? `<img class="fundo" src="${arq("_saida/triagem/" + fundo.miniatura)}">` : ""}
      <img class="logo" style="${st}" src="/api/config/marca?v=${Date.now()}" onerror="this.remove()"></div>`
    : `<div class="mudo">salve para ver a prévia da marca nova</div>`;
  const logo = $(".logo", box);
  if (logo) logo.onload = () => {
    const asp = logo.naturalWidth / Math.max(1, logo.naturalHeight);
    logo.style.width = `${asp <= 1.5 ? tam * 100 : Math.min(tam * Math.sqrt(asp) * 100, 40)}%`;
  };
}
async function salvarConfig() {
  const v = id => $("#cf-" + id).value.trim();
  const mud = { pasta_voos: v("pasta_voos"), pasta_luts: v("pasta_luts"), pasta_finais: v("pasta_finais"),
    pasta_melhores: v("pasta_melhores"),
    fonte_titulo: v("fonte_titulo"), fonte_texto: v("fonte_texto"), fonte_fina: v("fonte_fina"), lut_dlogm: v("lut_dlogm"),
    pastas_musicas: v("pastas_musicas").split(/\r?\n/).map(x => x.trim()).filter(Boolean),
    clipes_limpos: $("#cf-clipes_limpos").checked,
    marca: { arquivo: v("marca-arquivo"), posicao: v("marca-posicao"), tamanho: +v("marca-tamanho"), opacidade: +v("marca-opacidade") },
    vinheta: { abertura: v("vinheta-abertura"), encerramento: v("vinheta-encerramento"), max_s: +v("vinheta-max_s") || 6 } };
  try {
    const antes = E.cfg?.config.pasta_melhores;
    E.cfg = await api("/api/config", { mudancas: mud });
    if (E.cfg.config.pasta_melhores !== antes) { E.melhores = { pasta: E.cfg.config.pasta_melhores, total: E.cfg.melhores }; botaoMelhores(); carregarVoo(); }
    E.inicio.marca = E.cfg.resumo; infoMarca();
    await carregarConfig();
    $("#cf-status").innerHTML = `<span class="ok">salvo</span>` + ($("#cf-status").innerHTML ? " · " + $("#cf-status").innerHTML : "");
  } catch (e) { aviso(e.message); }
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
// travados durante uma tarefa: o que dispara outra tarefa. Salvar trecho e Liberar espaço têm as regras deles
const DURANTE_TAREFA = "button.pri:not(#ed-salvar):not(#esp-apagar), #bt-previa, #bt-montar, #bt-regerar, #bt-is-previa";
const DEPOIS_TAREFA = "button.pri:not(#ed-salvar):not(#esp-apagar), #bt-montar, #bt-is-previa";
const ETAPAS = { hiperlapse: "hiperlapse", analise: "analisando", planos: "planos", audio: "áudio", juntar: "juntando", conferir: "conferindo", takes: "takes" };
function acompanhar(j) {
  const t = $("#tarefa");
  t.classList.remove("oculto", "ok", "falhou");
  $$(DURANTE_TAREFA).forEach(b => b.disabled = true);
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
      $$(DEPOIS_TAREFA).forEach(b => b.disabled = false);
      renderStoryboard();
      $("#bt-cancelar").classList.add("oculto");
      if (j.codigo === 0) {
        t.classList.add("ok"); $("#tarefa-titulo").textContent += " — pronto";
        const avisos = j.log.filter(l => l.startsWith("AVISO: ")).map(l => l.slice(7));
        if (avisos.length) aviso(avisos.join("\n"), "info", 15000);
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
  const nome = $("#tarefa-titulo").textContent, inicio = j.inicio;
  let falhas = 0, vendo = false;
  poll = setInterval(async () => {
    if (vendo) return;  // a consulta anterior ainda não voltou
    vendo = true;
    try {
      const r = await api("/api/job");
      const voltou = falhas >= 3;
      falhas = 0;
      if (r.inicio !== inicio) {  // o programa foi fechado e aberto de novo: esta tarefa não existe mais
        clearInterval(poll); E.aposJob = null;
        if (r.rodando) return acompanhar(r);
        t.classList.add("oculto"); t.classList.remove("falhou");
        $$(DEPOIS_TAREFA).forEach(b => b.disabled = false);
        aviso(`O Edito Drone foi fechado no meio da tarefa "${nome}". Comece de novo: o que já tinha sido feito é reaproveitado.`, "erro", 12000);
        return carregarVoo();
      }
      if (voltou) { t.classList.remove("falhou"); $("#bt-cancelar").classList.remove("oculto"); }
      atualizar(r);
    } catch {
      if (++falhas !== 3) return;
      t.classList.add("falhou");
      $("#tarefa-barra").classList.remove("indef");
      $("#tarefa-titulo").textContent = nome + " — interrompida";
      $("#tarefa-tempo").textContent = "o Edito Drone não responde; abra de novo para continuar";
      $("#bt-cancelar").classList.add("oculto");
    } finally { vendo = false; }
  }, 800);
}
$("#bt-log").onclick = () => $("#tarefa-log").classList.toggle("oculto");
$("#bt-cancelar").onclick = () => api("/api/job/cancelar", {});

// depois dos outros arquivos (cor.js, previa.js, estilos.js, editar.js)
document.addEventListener("DOMContentLoaded", () => iniciar().catch(e => aviso(e.message)));
