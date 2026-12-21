// Edito Drone — traçado do voo (dronetools/tracado.py): um cartão por voo da pasta, com o desenho do GPS e o nome do
// lugar. O pôster sai na hora; o filme é uma tarefa. Usa de app.js: $, $$, E, api, arq, enc, esc, aviso, abrir, vazio,
// rodar, salvarProjeto.

const trNome = v => v.nome ?? ($("#m-titulo").value.trim().replace(/\s*[·•|,/–-]\s*[A-Z]{2}$/, ""));
const trAmostra = (v, nome) => `/api/tracado/amostra?pasta=${enc(E.pasta)}&voo=${enc(v.id)}&nome=${enc(nome)}`;

$("#tr-ir-montar").onclick = ev => {
  ev.preventDefault();
  $(`#passos [data-aba="montar"]`).click();
  $("#g-mais").open = true;
  $("#m-final_tracado").closest("label").scrollIntoView({ block: "center" });
};

async function carregarTracado() {
  const box = $("#lista-tracado"), pasta = E.pasta;
  if (!E.voo?.triagem) { vazio(box, "Rode a triagem deste voo primeiro (passo 1): é ela que lê o GPS dos takes."); return; }
  if (E.tracadoPasta !== pasta) vazio(box, "lendo o GPS dos takes…");
  let r;
  try { r = await api(`/api/tracado?pasta=${enc(pasta)}`); } catch (e) { aviso(e.message); return; }
  if (E.pasta !== pasta) return;
  E.tracadoPasta = pasta;
  trMostrar(r.voos);
}
function trMostrar(voos) {
  const box = $("#lista-tracado");
  E.tracados = voos;
  if (!voos.length) { vazio(box, "Estes takes não têm GPS gravado (ou o drone não saiu do lugar): não há caminho para desenhar."); return; }
  box.innerHTML = voos.map(v => {
    const nome = trNome(v), km = v.metros >= 1000 ? `${(v.metros / 1000).toFixed(1).replace(".", ",")} km` : `${v.metros} m`;
    return `<div class="final tracado" data-voo="${esc(v.id)}">
      <img class="amostra" src="${trAmostra(v, nome)}" alt="desenho do voo de ${esc(v.quando)}">
      <div class="info"><span><b>${esc(v.quando)}</b><br><span class="mudo">${v.takes} take${v.takes > 1 ? "s" : ""} · ${km} gravados</span></span></div>
      <div class="nome"><input data-tr-nome maxlength="60" value="${esc(nome)}" placeholder="nome do lugar" aria-label="nome do lugar"></div>
      <div class="acoes">
        <button class="sec mini" data-tr-poster>${v.poster ? "Refazer pôster" : "Salvar pôster"}</button>
        <button class="pri mini" data-tr-filme title="9:16, 7 segundos, sem som: o avião desenha o voo e termina no símbolo">${v.filme ? "Refazer filme" : "Criar filme"}</button>
        ${v.poster ? `<button class="sec mini" data-tr-abrir="${esc(v.poster.rel)}">ver pôster na pasta</button>` : ""}
        ${v.filme ? `<button class="sec mini" data-tr-abrir="${esc(v.filme.rel)}">ver filme na pasta</button>` : ""}
      </div>
      ${v.filme ? `<video src="${arq(v.filme.rel, v.filme.mtime)}" controls preload="metadata" playsinline></video>` : ""}</div>`;
  }).join("");
  $$(".tracado", box).forEach(card => {
    const v = voos.find(x => x.id === card.dataset.voo), campo = $("[data-tr-nome]", card);
    campo.onchange = () => {
      v.nome = campo.value.trim();
      $(".amostra", card).src = trAmostra(v, v.nome);
      salvarProjeto({ tracado: Object.fromEntries(E.tracados.filter(x => x.nome != null).map(x => [x.id, x.nome])) });
    };
    $("[data-tr-poster]", card).onclick = async ev => {
      ev.target.disabled = true;
      try {
        const r = await api("/api/tracado/poster", { pasta: E.pasta, voo: v.id, nome: campo.value.trim() });
        aviso(`Pôster salvo: ${r.arquivo}`, "info", 4000);
        trMostrar(r.voos.map(x => ({ ...x, nome: E.tracados.find(y => y.id === x.id)?.nome ?? x.nome })));
      } catch (e) { aviso(e.message); ev.target.disabled = false; }
    };
    $("[data-tr-filme]", card).onclick = () => rodar("tracado", { voo: v.id, nome: campo.value.trim() }, carregarTracado);
    $$("[data-tr-abrir]", card).forEach(b => b.onclick = () => abrir(b.dataset.trAbrir));
  });
}
