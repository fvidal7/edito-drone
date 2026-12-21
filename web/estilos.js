// Edito Drone — estilos (Etapa 4): um estilo preenche as opções da aba Gerar vídeo (estilos/*.json, conferidos em
// dronetools/estilo.py). Um voo novo abre no estilo padrão; "Salvar como meu padrão" troca esse padrão.
// Usa de app.js: $, E, api, aviso, esc, COR_PADRAO, CFG_FMT, salvarProjeto, salvarCor, sincronizarCor, recortado, aceitaTrios,
// ajustarPlanos, analisarMusica, infoRecorte, marcarDesatualizado, resumoGrupos.

const ladoFmt = () => recortado(E.formato) ? "vertical" : "horizontal";
const estiloDe = nome => (E.inicio?.estilos || []).find(e => e.nome === nome && !e.erro);
// o estilo do voo aberto: o que você escolheu nele ou, num voo novo, o padrão
const estiloDoVoo = () => estiloDe(E.voo?.projeto?.estilo) || estiloDe(E.inicio?.estilo_padrao);

// a cor do estilo; uma LUT que não está na pasta fica de fora
function corDoEstilo(e) {
  const c = { ...COR_PADRAO, ...(e?.cor || {}) };
  if (c.lut && !(E.inicio?.luts || []).some(l => l.nome === c.lut)) c.lut = "";
  if (!lookDe(c.look)) c.look = COR_PADRAO.look;
  return c;
}
// duração e planos do estilo, no formato atual
function porDuracao(e) {
  if (!e) return;
  const c = CFG_FMT[E.formato];
  $("#m-duracao").value = Math.min(c.max, Math.max(c.min, e.duracao[ladoFmt()]));
  [$("#m-plano_min").value, $("#m-plano_max").value] = e.planos[ladoFmt()];
}
// todas as opções do storyboard (a cor e o modelo do título são do voo: quem chama decide)
function porEstilo(e) {
  if (!e) return;
  porDuracao(e);
  $("#m-fps").value = e.fps; $("#m-ordem").value = e.ordem;
  $("#m-speed_ramp").checked = e.rampa; $("#m-conform").checked = e.conform; $("#m-camera_lenta").checked = e.camera_lenta;
  $("#m-zoom_lento").checked = e.zoom_lento; $("#m-trios").value = e.trios ?? 0;
  $("#m-repetir").checked = false;  // vale só para o vídeo em que foi pedido
}
// as opções da tela como um estilo
function estiloDaTela() {
  const lado = ladoFmt();
  return { duracao: { [lado]: +$("#m-duracao").value }, planos: { [lado]: [+$("#m-plano_min").value, +$("#m-plano_max").value] },
    fps: $("#m-fps").value, ordem: $("#m-ordem").value, rampa: $("#m-speed_ramp").checked, conform: $("#m-conform").checked,
    camera_lenta: $("#m-camera_lenta").checked, zoom_lento: $("#m-zoom_lento").checked, trios: +$("#m-trios").value, modelo_titulo: $("#m-modelo_titulo").value,
    cor: { look: E.cor.look, intensidade: +E.cor.intensidade, lut: E.cor.lut, lut_intensidade: +E.cor.lut_intensidade } };
}
// o ritmo e a cor são os do estilo? (a duração e o modelo do título mudam de vídeo para vídeo: só com `tudo`)
function mesmoEstilo(e, t, tudo = false) {
  const lado = ladoFmt(), c = corDoEstilo(e), [a, b] = e.planos[lado], [ta, tb] = t.planos[lado];
  return a === ta && b === tb && ["fps", "ordem", "rampa", "conform", "camera_lenta", "zoom_lento"].every(k => e[k] === t[k])
    && (!aceitaTrios(E.formato) || (e.trios ?? 0) === t.trios)
    && c.look === t.cor.look && +c.intensidade === t.cor.intensidade && c.lut === t.cor.lut
    && (!c.lut || +c.lut_intensidade === t.cor.lut_intensidade)
    && (!tudo || (e.duracao[lado] === t.duracao[lado] && e.modelo_titulo === t.modelo_titulo));
}
function montarEstilos() {
  const sel = $("#m-estilo");
  sel.innerHTML = "";
  for (const e of E.inicio.estilos) {
    const o = new Option(e.titulo + (e.nome === E.inicio.estilo_padrao ? " (padrão)" : "") + (e.erro ? " — com erro" : ""), e.nome);
    o.disabled = !!e.erro;
    sel.add(o);
  }
  const mao = new Option("ajustado à mão", "");
  mao.hidden = true;
  sel.add(mao);
}
// o campo Estilo mostra o que está na tela: um dos estilos ou "ajustado à mão"
function mostrarEstilo() {
  const sel = $("#m-estilo");
  if (!sel.options.length) return;
  const t = estiloDaTela(), bons = E.inicio.estilos.filter(e => !e.erro);
  const igual = [estiloDoVoo(), ...bons].find(e => e && mesmoEstilo(e, t));
  sel.value = igual?.nome || "";
  const ruim = E.inicio.estilos.find(e => e.erro), falta = igual?.cor.lut && !corDoEstilo(igual).lut;
  $("#m-estilo-info").innerHTML = ruim ? `<span class="alerta">${esc(ruim.nome)}.json: ${esc(ruim.erro)}</span>`
    : falta ? `<span class="alerta">a LUT ${esc(igual.cor.lut)} não está na pasta de LUTs</span>` : esc(igual?.descricao || "");
  const padrao = estiloDe(E.inicio.estilo_padrao);
  $("#bt-estilo-padrao").hidden = !!padrao && mesmoEstilo(padrao, t, true);
}
// anota no voo qual estilo ele usa
function estiloNoVoo(ajustes) {
  salvarProjeto(ajustes);
  if (E.voo) E.voo.projeto = { ...(E.voo.projeto || {}), ...ajustes };
}

$("#m-estilo").onchange = ev => {
  const e = estiloDe(ev.target.value);
  if (!e) return;
  porEstilo(e);
  $("#m-modelo_titulo").value = e.modelo_titulo;
  E.cor = corDoEstilo(e); sincronizarCor(); salvarCor();
  estiloNoVoo({ estilo: e.nome, modelo_titulo: e.modelo_titulo });
  $("#o-duracao").textContent = $("#m-duracao").value;
  ajustarPlanos(); analisarMusica(); infoRecorte(); marcarDesatualizado(); resumoGrupos();
};
$("#bt-estilo-padrao").onclick = async () => {
  try {
    Object.assign(E.inicio, await api("/api/estilo/padrao", { estilo: estiloDaTela() }));
    if (E.voo) estiloNoVoo({ estilo: E.inicio.estilo_padrao });
    montarEstilos(); mostrarEstilo();
    aviso("Salvo: os voos novos abrem com estas opções.", "info", 4000);
  } catch (e) { aviso(e.message); }
};
