// Edito Drone — prévia ao vivo (Etapa 2): o storyboard tocando ao lado dele, sem renderizar nada.
//
// O servidor (/api/previa, dronetools/previa.py) manda os planos com os números do render: trecho do take,
// velocidade (câmera lenta, conform, speed ramp), recorte, a tabela de cor de cada plano, título, marca e o
// escurecimento do fim. A página só toca: dois <video> com as versões leves dos takes se revezam (um toca, o
// outro já espera parado no começo do próximo plano), e quem manda no tempo é a música, porque os cortes caem na
// batida. A cor é aplicada por WebGL com a tabela 3D, e o escurecimento das bordas do look, à parte. Uma cena com 3 takes
// juntos tem um <video> por faixa: cada "vez" (PV.vids) guarda três, e nos planos comuns só o primeiro trabalha. Numa ilusão,
// quem junta os takes é o ilusoes.js.
// Usa de app.js: $, $$, E, api, arq, enc, esc, fmtS, fmtT, curto, guardado, guardar, opcoesCor, recortado,
// infoFmt, miniatura, girada, aviso, editarPlano, tresImagens; de editar.js: takeDe; de corcena.js: ccLooks; de ilusoes.js: ilDesenhar, ilFundo, ilNome.

const PV = {
  d: null, vids: [], ativo: 0, k: -1, tocando: false, t: 0, raf: 0, pedido: 0, tAtualizar: 0,
  gl: null, luts: new Map(), lutPedidas: new Set(), mus: new Audio(), musUrl: "", relogio0: 0, semMusica: false,
  sel: null, faixa: 1, alvo: null, poll: 0, escala: 1, aoVivo: null, semAjuste: null, folhas: new Map(), legVisto: null,
};
PV.mus.preload = "auto";

function pvVideo() {
  const v = document.createElement("video");
  v.preload = "auto"; v.muted = true; v.playsInline = true; v.crossOrigin = "anonymous";
  v.addEventListener("seeked", () => { if (!PV.tocando) pvDesenhar(); });
  v.addEventListener("loadeddata", () => { if (!PV.tocando) pvDesenhar(); });
  $("#pv-videos").appendChild(v);
  return v;
}
PV.vids = [0, 1].map(() => ({ k: null, adiantado: false, v: [pvVideo(), pvVideo(), pvVideo()] }));
const pvPausar = vez => vez.v.forEach(v => v.pause());
// os takes que tocam juntos numa peça (três, de cima para baixo, ou ela mesma) e os de todas as peças
const pvPartes = p => p.faixas || [p];
const pvTakes = d => d.pecas.flatMap(pvPartes);

// ------------------------------------------------------------------ WebGL: recorte, tabela de cor, vinheta, fade
const PV_VS = `#version 300 es
in vec2 p; out vec2 uv;
void main() { uv = vec2(p.x * 0.5 + 0.5, 0.5 - p.y * 0.5); gl_Position = vec4(p, 0.0, 1.0); }`;
const PV_FS = `#version 300 es
precision highp float; precision highp sampler3D;
in vec2 uv; out vec4 cor;
uniform sampler2D video; uniform sampler3D tabela;
uniform sampler2D ajuste; // desfaz a conversão de cor do navegador (calibração), por canal
uniform vec4 fonte;      // x, y, largura, altura do pedaço do take (0-1)
uniform vec4 giro;       // cosseno e seno do horizonte torto; largura e altura do take (px), já girado
uniform vec2 tela;       // largura e altura da saída (px), para a vinheta
uniform float n, vinheta, fade;
uniform float quarto;    // take que entra girado 90° (girar.py): 1 = horário, -1 = anti-horário, 0 = não
void main() {
  vec2 d0 = (uv - 0.5) * fonte.zw * giro.zw;
  d0 = vec2(d0.x * giro.x - d0.y * giro.y, d0.x * giro.y + d0.y * giro.x);
  vec2 q = fonte.xy + fonte.zw * 0.5 + d0 / giro.zw;      // no take girado; de volta ao quadro da versão leve:
  if (quarto > 0.5) q = vec2(q.y, 1.0 - q.x);
  else if (quarto < -0.5) q = vec2(1.0 - q.y, q.x);
  vec3 c = texture(video, q).rgb;
  vec3 a = c * (255.0 / 256.0) + 0.5 / 256.0;
  c = vec3(texture(ajuste, vec2(a.r, 0.5)).r, texture(ajuste, vec2(a.g, 0.5)).g, texture(ajuste, vec2(a.b, 0.5)).b);
  c = texture(tabela, c * ((n - 1.0) / n) + 0.5 / n).rgb;
  if (vinheta > 0.0) {   // ffmpeg vignette: cos(ângulo * d)^4, d = distância ao centro / meia diagonal
    float d = length((uv - 0.5) * tela) / length(tela * 0.5);
    float k = d > 1.0 ? 0.0 : pow(cos(vinheta * d), 4.0);
    c *= k;
  }
  cor = vec4(c * fade, 1.0);
}`;

function pvGl() {
  if (PV.gl !== null) return PV.gl;
  const cv = $("#pv-canvas");
  const gl = cv.getContext("webgl2", { alpha: false, antialias: false, premultipliedAlpha: false });
  if (!gl) { PV.gl = false; return false; }
  const sh = (tipo, src) => {
    const s = gl.createShader(tipo); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  };
  try {
    const pr = gl.createProgram();
    gl.attachShader(pr, sh(gl.VERTEX_SHADER, PV_VS)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, PV_FS));
    gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(pr));
    gl.useProgram(pr);
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(pr, "p");
    gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const u = {};
    for (const k of ["video", "tabela", "ajuste", "fonte", "giro", "tela", "n", "vinheta", "fade", "quarto"]) u[k] = gl.getUniformLocation(pr, k);
    gl.uniform1i(u.video, 0); gl.uniform1i(u.tabela, 1); gl.uniform1i(u.ajuste, 2);
    const tex = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
      [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    PV.gl = { gl, u, tex, pr, loc };
    PV.identidade = null;
    pvAjuste(null);
  } catch (e) { console.error("prévia: WebGL", e); PV.gl = false; }
  return PV.gl;
}
// tabela 3D (n³ RGB) numa textura; a "identidade" serve enquanto a do plano não chega
function pvTextura3D(dados, n) {
  const { gl } = PV.gl;
  const t = gl.createTexture();
  gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_3D, t);
  gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
  gl.texImage3D(gl.TEXTURE_3D, 0, gl.RGB8, n, n, n, 0, gl.RGB, gl.UNSIGNED_BYTE, dados);
  for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
    [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_R, gl.CLAMP_TO_EDGE]])
    gl.texParameteri(gl.TEXTURE_3D, k, v);
  gl.activeTexture(gl.TEXTURE0);
  return t;
}
function pvIdentidade(n) {
  if (PV.identidade?.n === n) return PV.identidade.t;
  const a = new Uint8Array(n * n * n * 3);
  let i = 0;
  for (let b = 0; b < n; b++) for (let g = 0; g < n; g++) for (let r = 0; r < n; r++) {
    a[i++] = Math.round(r * 255 / (n - 1)); a[i++] = Math.round(g * 255 / (n - 1)); a[i++] = Math.round(b * 255 / (n - 1));
  }
  PV.identidade = { n, t: pvTextura3D(a, n) };
  return PV.identidade.t;
}
async function pvTabela(chave) {
  if (!PV.gl || PV.luts.has(chave) || PV.lutPedidas.has(chave)) return;
  PV.lutPedidas.add(chave);
  try {
    const r = await fetch(`/api/previa/cor?chave=${enc(chave)}`);
    if (!r.ok) throw new Error(`erro ${r.status}`);
    const dados = new Uint8Array(await r.arrayBuffer());
    const n = PV.d?.tabela_n || 25;
    if (dados.length !== n * n * n * 3) throw new Error("tabela de cor com tamanho errado");
    PV.luts.set(chave, pvTextura3D(dados, n));
    if (PV.aoVivo?.ate === chave) pvSolta(true);
    pvRedesenhar();
  } catch (e) { console.warn("prévia: tabela de cor", e); }
  finally { PV.lutPedidas.delete(chave); }
}

// ------------------------------------------------------------------ a cor de uma cena enquanto os controles andam
// (corcena.js): a tabela que veio com o ajuste vale para todas as peças da cena até a gravada chegar
const pvCena = p => { const v = E.sb?.visual?.[p.n - 1]; return (v?.faixas?.[p.faixa] || v)?.cena || p.cena; };
// a prévia está num plano com esta cena? (sem prévia, não há para onde ir)
const pvMostra = cena => { const p = PV.d?.pecas[PV.k]; return !p || pvPartes(p).some(q => pvCena(q) === cena); };
const pvRedesenhar = () => { if (!PV.tocando) pvDesenhar(); };
const pvTexturaDe = t => ({ tex: pvGl() ? pvTextura3D(t.tab, PV.d?.tabela_n || 25) : null, vinheta: t.vinheta });
function pvAoVivo(cena, t) {
  if (PV.aoVivo?.tex) PV.gl.gl.deleteTexture(PV.aoVivo.tex);
  PV.aoVivo = { cena, ...pvTexturaDe(t), ate: null };
  pvRedesenhar();
}
// o ajuste foi gravado: a tabela ao vivo sai quando a do servidor estiver pronta (sem piscar) ou, com `ja`, agora
function pvSolta(ja = false) {
  const a = PV.aoVivo; if (!a) return;
  const p = ja || !PV.d ? null : pvTakes(PV.d).find(x => pvCena(x) === a.cena);
  if (p && !a.gravada) { a.gravada = true; return; }      // a prévia com a cor gravada ainda vai chegar (pvAbrir)
  if (p && !PV.luts.has(p.cor)) { a.ate = p.cor; pvTabela(p.cor); return; }
  if (a.tex) PV.gl.gl.deleteTexture(a.tex);
  PV.aoVivo = null;
  pvRedesenhar();
}

// calibração: a curva (256 valores por canal) que leva o que o navegador mostra ao que o ffmpeg decodifica
function pvAjuste(inv) {
  const { gl } = PV.gl;
  const dados = new Uint8Array(256 * 3);
  for (let x = 0; x < 256; x++) for (let ch = 0; ch < 3; ch++) dados[x * 3 + ch] = inv ? inv[ch][x] : x;
  if (!PV.texAjuste) PV.texAjuste = gl.createTexture();
  gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, PV.texAjuste);
  gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB8, 256, 1, 0, gl.RGB, gl.UNSIGNED_BYTE, dados);
  for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
    [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
  gl.activeTexture(gl.TEXTURE0);
}
// mede num quadro de verdade: o mesmo quadro de um proxy no navegador e no ffmpeg; a curva vai para PV.calibracao
async function pvCalibrar() {
  const p = PV.d?.pecas.find(x => x.proxy), pasta = E.pasta;  // o voo pode trocar no meio da medida
  if (!p || !PV.gl || PV.calibrando || PV.calibrado) return;
  PV.calibrando = true;
  const v = document.createElement("video");
  try {
    Object.assign(v, { muted: true, playsInline: true, preload: "auto", src: pvUrl(p) });
    const espera = (ev, ms = 8000) => Promise.race([new Promise(ok => v.addEventListener(ev, ok, { once: true })),
      new Promise((_, erro) => setTimeout(() => erro(new Error("tempo esgotado")), ms))]);
    await espera("loadeddata");
    const quadro = Promise.race([new Promise(ok => v.requestVideoFrameCallback((n, m) => ok(m.mediaTime))),
      new Promise((_, erro) => setTimeout(() => erro(new Error("tempo esgotado")), 8000))]);
    v.currentTime = p.inicio + Math.min(1, p.dur_fonte / 2);
    const t = await quadro;
    const r = await fetch(`/api/previa/quadro?pasta=${enc(pasta)}&arquivo=${enc(p.arquivo)}&t=${t}`);
    if (!r.ok) throw new Error(`erro ${r.status}`);
    const [w, h] = (r.headers.get("X-Tamanho") || "0x0").split("x").map(Number);
    const ref = new Uint8Array(await r.arrayBuffer());
    if (ref.length !== w * h * 3 || v.videoWidth !== w || v.videoHeight !== h) throw new Error("quadro de tamanho diferente");
    // o mesmo caminho do desenho: o quadro vira textura WebGL e é lido de volta como veio
    const gl = document.createElement("canvas").getContext("webgl2");
    const tx = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tx);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, v);
    gl.bindFramebuffer(gl.FRAMEBUFFER, gl.createFramebuffer());
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tx, 0);
    const px = new Uint8Array(w * h * 4);
    gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    // valor no navegador -> média do valor no ffmpeg; onde faltam pixels, interpola; depois, nunca descendo
    const inv = [0, 1, 2].map(ch => {
      const soma = new Float64Array(256), n = new Float64Array(256);
      for (let i = 0, j = 0; j < ref.length; i += 4, j += 3) { soma[px[i + ch]] += ref[j + ch]; n[px[i + ch]]++; }
      const pts = [];
      for (let x = 0; x < 256; x++) if (n[x] >= 8) pts.push([x, soma[x] / n[x]]);
      if (pts.length < 8) return null;
      if (pts[0][0] > 0) pts.unshift([0, Math.max(0, pts[0][1] - pts[0][0])]);
      if (pts.at(-1)[0] < 255) pts.push([255, Math.min(255, pts.at(-1)[1] + 255 - pts.at(-1)[0])]);
      const t8 = new Uint8Array(256);
      let j = 1, ant = 0;
      for (let x = 0; x < 256; x++) {
        while (j < pts.length - 1 && pts[j][0] < x) j++;
        const [x0, y0] = pts[j - 1], [x1, y1] = pts[j];
        const y = x1 > x0 ? y0 + (y1 - y0) * (x - x0) / (x1 - x0) : y0;
        ant = Math.max(ant, Math.round(y));
        t8[x] = Math.min(255, ant);
      }
      return t8;
    });
    if (inv.some(x => !x)) throw new Error("quadro sem variedade de tons");
    let antes = 0, depois = 0;
    for (let i = 0, j = 0; j < ref.length; i += 4, j += 3) for (let ch = 0; ch < 3; ch++) {
      antes += Math.abs(px[i + ch] - ref[j + ch]); depois += Math.abs(inv[ch][px[i + ch]] - ref[j + ch]);
    }
    PV.calibracao = { arquivo: p.arquivo, t, antes: +(antes / ref.length).toFixed(2), depois: +(depois / ref.length).toFixed(2),
      curva: [0, 10, 20, 40, 80, 120, 160, 200, 240, 255].map(x => [x, inv[1][x]]) };
    PV.calibrado = true;
    pvAjuste(inv);
    if (!PV.tocando) pvDesenhar();
  } catch (e) { console.warn("prévia: calibração de cor", e); }
  finally { PV.calibrando = false; v.removeAttribute("src"); v.load(); }
}

// ------------------------------------------------------------------ tempo: plano, trecho do take, velocidade
function pvPeca(t) {
  const ps = PV.d.pecas;
  for (let k = 0; k < ps.length; k++) if (t < ps[k].no_video + ps[k].duracao) return k;
  return ps.length - 1;
}
// segundo do take mostrado `tau` s depois do começo do plano (montagem._expr_rampa: velocidade linear no tempo
// do take, 1x → pico no meio → 1x)
function pvSrc(p, tau) {
  tau = Math.max(0, Math.min(tau - (p.atraso || 0), p.duracao));   // numa virada, um take chega depois e o outro sai antes
  if (p.rampa > 1) {
    const H = p.dur_fonte / 2, a = p.rampa - 1, tH = H / a * Math.log(p.rampa);
    const u = tau < tH ? H / a * (Math.exp(tau * a / H) - 1)
      : H + H / a * (p.rampa - p.rampa * Math.exp(-(tau - tH) * a / H));
    return p.inicio + Math.min(u, p.dur_fonte);
  }
  return p.inicio + tau * (p.fator || 1);
}
function pvTaxa(p, s) {
  if (p.rampa > 1) {
    const H = p.dur_fonte / 2, a = p.rampa - 1, u = s - p.inicio;
    return Math.max(0.25, u < H ? 1 + a * u / H : p.rampa - a * (u - H) / H);
  }
  return Math.max(0.0625, p.fator || 1);
}
function pvTempo() {
  if (!PV.tocando) return PV.t;
  const M = PV.mus, ini = PV.d.musica.inicio;
  if (!PV.semMusica && !M.paused && !M.ended && M.readyState >= 2) {
    const t = M.currentTime - ini;
    PV.relogio0 = performance.now() - t * 1000;
    return t;
  }
  return (performance.now() - PV.relogio0) / 1000;
}
const pvUrl = p => p.proxy ? arq(p.proxy.rel, p.proxy.v) : "";

// o próximo plano começa a rodar escondido um pouco antes do corte: um <video> parado leva até 0,25 s para arrancar
const PV_ANTES = 0.35;
// põe os <video> da vez no plano k, `tau` s depois do começo dele (parados). `adiantar`: alguns décimos antes do começo,
// para arrancar antes do corte
function pvPreparar(vez, k, tau = 0, adiantar = false) {
  const p = PV.d?.pecas[k];
  vez.adiantado = false; vez.k = p ? k : null;
  if (!p) return;
  const partes = pvPartes(p);
  vez.v.slice(partes.length).forEach(v => v.pause());
  partes.forEach((q, i) => {
    const v = vez.v[i], url = pvUrl(q);
    if (!url) return;
    if (v.dataset.url !== url) { v.src = url; v.dataset.url = url; }
    let s = pvSrc(q, tau);
    v.playbackRate = pvTaxa(q, s);
    if (adiantar && !q.atraso) s = Math.max(0, s - PV_ANTES * v.playbackRate);
    if (Math.abs(v.currentTime - s) > 0.02) v.currentTime = s;
  });
}
// os pares take–<video> da vez que já têm versão leve para mostrar
const pvPares = vez => (vez.k == null || !PV.d.pecas[vez.k] ? [] : pvPartes(PV.d.pecas[vez.k]).map((q, i) => [q, vez.v[i]]))
  .filter(([q, v]) => q.proxy && v.dataset.url === pvUrl(q));
const pvRodar = vez => pvPares(vez).forEach(([, v]) => v.play().catch(() => {}));

function pvIr(t, tocar = PV.tocando) {
  const d = PV.d; if (!d) return;
  t = Math.max(0, Math.min(t, d.duracao - 0.04));
  PV.t = t;
  const k = pvPeca(t);
  PV.k = k;
  const [a, b] = [PV.vids[PV.ativo], PV.vids[1 - PV.ativo]];
  pvPausar(a); pvPausar(b);
  pvPreparar(a, k, t - d.pecas[k].no_video);
  pvPreparar(b, k + 1, 0);
  if (tocar) pvTocar(true, true);
  else { PV.mus.pause(); pvDesenhar(); }
  pvControles();
}

function pvTocar(sim = !PV.tocando, ja = false) {
  const d = PV.d; if (!d) return;
  if (sim) {
    if (!ja && PV.t >= d.duracao - 0.1) { pvIr(0, false); }
    const t = PV.t;
    PV.tocando = true;
    PV.relogio0 = performance.now() - t * 1000;
    const M = PV.mus;
    if (!PV.semMusica && PV.musUrl) {
      try { M.currentTime = d.musica.inicio + t; } catch {}
      M.volume = 1;
      M.play().catch(() => { PV.semMusica = true; });
    }
    pvRodar(PV.vids[PV.ativo]);
    cancelAnimationFrame(PV.raf);
    PV.raf = requestAnimationFrame(pvQuadro);
  } else {
    PV.t = pvTempo();
    PV.tocando = false;
    PV.mus.pause();
    PV.vids.forEach(pvPausar);
    pvIr(PV.t, false);
  }
  pvControles();
}

function pvQuadro() {
  const d = PV.d;
  if (!d || !PV.tocando) return;
  PV.raf = requestAnimationFrame(pvQuadro);
  if (!$("#aba-montar").classList.contains("ativa")) { pvTocar(false); return; }
  let t = pvTempo();
  if (t >= d.duracao) { PV.t = d.duracao - 0.04; pvTocar(false); return; }
  const k = pvPeca(t);
  if (k !== PV.k) {     // corte: a outra vez já está no começo do próximo plano
    const velho = PV.vids[PV.ativo];
    const outro = PV.vids[1 - PV.ativo];
    if (outro.k === k && pvPares(outro).length) PV.ativo = 1 - PV.ativo;
    else pvPreparar(velho, k, t - d.pecas[k].no_video);
    pvRodar(PV.vids[PV.ativo]);
    const resto = PV.vids[1 - PV.ativo];
    pvPausar(resto);
    pvPreparar(resto, k + 1, 0, true);
    PV.k = k;
    pvControles();
  }
  const p = d.pecas[k];
  for (const [q, v] of pvPares(PV.vids[PV.ativo])) {
    const s = pvSrc(q, t - p.no_video), tq = t - p.no_video - (q.atraso || 0);
    if (p.ilusao?.tipo === "virada" && (tq < 0 || tq > q.duracao)) {     // ainda não chegou ou já saiu: parado na ponta dele
      if (!v.paused) v.pause();
      if (!v.seeking && Math.abs(v.currentTime - s) > 0.05) v.currentTime = s;
      continue;
    }
    // a música manda: pouca diferença se corrige acelerando ou freando de leve; muita, com um salto
    const taxa = pvTaxa(q, s), dif = s - v.currentTime;
    if (!v.seeking && Math.abs(dif) > 0.35) v.currentTime = s;
    const alvo = Math.abs(dif) > 0.02 ? taxa * (1 + Math.max(-0.25, Math.min(0.25, dif * 1.5))) : taxa;
    if (Math.abs(v.playbackRate - alvo) > 0.005) v.playbackRate = Math.max(0.0625, alvo);
    if (v.paused && !v.seeking) v.play().catch(() => {});
  }
  // o próximo plano arranca escondido, para estar rodando no corte
  const prox = PV.vids[1 - PV.ativo], falta = p.no_video + p.duracao - t;
  if (d.pecas[k + 1] && prox.k === k + 1 && !prox.adiantado && falta < PV_ANTES) {
    prox.adiantado = true;
    for (const [q, v] of pvPares(prox)) {
      if (!v.paused || q.atraso) continue;
      const s0 = pvSrc(q, 0), r = pvTaxa(q, s0), quer = s0 - falta * r;
      if (quer < 0) { prox.adiantado = false; continue; }     // o take começa no trecho: arranca mais perto do corte
      if (Math.abs(v.currentTime - quer) > 0.04) v.currentTime = quer;
      v.playbackRate = r;
      v.play().catch(() => {});
    }
  }
  // fim da música: o mesmo fade do áudio final
  const resta = d.duracao - t;
  if (!PV.semMusica) PV.mus.volume = resta < d.musica.fade ? Math.max(0, resta / d.musica.fade) : 1;
  PV.t = t;
  pvDesenhar(t);
  pvRelogio(t);
}

// pedaço do take que vai para a tela (0-1), `tau` s depois do começo do plano: o recorte 9:16 que anda com a cena ou
// "cobrir" centrado, com o zoom lento por cima (dronetools/movimento.py faz a mesma conta no render). Com o horizonte
// nivelado, quem desenha gira a janela, e aqui ela encolhe para não passar da borda
// valor dos pontos [[s do arquivo, v]] no instante s, reta entre eles
function pvEm(pts, s) {
  let x = pts[0][1];
  for (let i = 1; i < pts.length; i++) {
    if (s <= pts[i][0]) {
      const [t0, x0] = pts[i - 1], [t1, x1] = pts[i];
      return t1 > t0 ? x0 + (x1 - x0) * Math.max(0, Math.min(1, (s - t0) / (t1 - t0))) : x1;
    }
    x = pts[i][1];
  }
  return x;
}
// num take vertical de uma faixa, onde fica a tira que aparece (% da altura, 0 = em cima), para a miniatura
function pvAltura(q) {
  if (!q.recorte?.pontos || q.recorte.girar || !PV.d) return null;
  const k = Math.min(1, q.largura / q.altura * (q.h || PV.d.saida[1]) / PV.d.saida[0]);
  if (k >= 1) return null;
  const c = Math.max(k / 2, Math.min(1 - k / 2, pvEm(q.recorte.pontos, q.inicio + q.dur_fonte / 2)));
  return +((c - k / 2) / (1 - k) * 100).toFixed(1);
}
function pvFonte(p, s, vw, vh, tau = 0) {
  const z0 = p.zoom ? p.zoom[0] + (p.zoom[1] - p.zoom[0]) * Math.max(0, Math.min(1, tau / Math.max(0.001, p.duracao))) : 1, g = Math.abs(p.giro || 0) * Math.PI / 180;
  const W = PV.d.saida[0], H = p.h || PV.d.saida[1];   // com 3 takes juntos, o tamanho da faixa
  const A = W / H, z = z0 * (Math.cos(g) + Math.max(A, 1 / A) * Math.sin(g));
  if (p.recorte.tipo === "inteiro") {      // numa ilusão, que depois tira dele os pedaços
    const zi = Math.cos(g) + Math.max(vw / vh, vh / vw) * Math.sin(g);
    return [(1 - 1 / zi) / 2, (1 - 1 / zi) / 2, 1 / zi, 1 / zi];
  }
  if (p.recorte.tipo === "faixa") {
    const w = p.recorte.w, c = Math.max(w / 2, Math.min(1 - w / 2, pvEm(p.recorte.pontos, s)));
    return [c - w / z / 2, (1 - 1 / z) / 2, w / z, 1 / z];
  }
  // cobrir: centrado; de um take vertical numa faixa, a tira com o centro em `pontos` (o zoom fica em volta dele)
  const a = vw / vh, hb = Math.min(1, a / A);
  const w = Math.min(1, A / a) / z, h = hb / z;
  const c = p.recorte.pontos && hb < 1 ? Math.max(hb / 2, Math.min(1 - hb / 2, pvEm(p.recorte.pontos, s))) : 0.5;
  return [(1 - w) / 2, c - h / 2, w, h];
}

function pvFade(t) {
  const d = PV.d, f = d.fade_final;
  return f > 0 && t > d.duracao - f ? Math.max(0, (d.duracao - t) / f) : 1;
}

function pvDesenhar(t = PV.t) {
  const d = PV.d; if (!d) return;
  const k = pvPeca(t), p = d.pecas[k], vez = PV.vids[PV.ativo], partes = pvPartes(p);
  const fade = pvFade(t);
  // título e marca por cima (como no render: depois da cor, antes do fade)
  if (d.titulo) {
    const j = d.titulo;
    let a = 0;
    if (t >= j.inicio && t <= j.fim) a = Math.min(1, (t - j.inicio) / j.fade, (j.fim - t) / j.fade);
    $("#pv-titulo").style.opacity = Math.max(0, a) * fade;
  }
  pvLegendas(t, fade);
  if (d.marca) $("#pv-marca").style.opacity = d.marca.opacidade * fade;
  const msg = $("#pv-msg");
  const sem = partes.filter(q => !q.proxy), pares = pvPares(vez);
  if (sem.length) {
    msg.hidden = false; msg.textContent = `versão leve do ${sem.map(q => q.curto).join(", ")} sendo preparada…`;
    if (sem.length === partes.length || p.ilusao) { pvLimpar(); return; }
  }
  if (vez.k !== k || pares.some(([, v]) => v.readyState < 2 || !v.videoWidth)) return;   // ainda abrindo: fica o último quadro
  if (sem.length) pvLimpar();       // a faixa sem versão leve fica escura
  else if (msg.dataset.tipo !== "fixo") msg.hidden = true;
  const G = pvGl(), ctx = G ? null : $("#pv-canvas").getContext("2d");
  if (p.ilusao) return ilDesenhar(p, pares, t - p.no_video, fade, G, ctx);
  for (const [q, v] of pares) pvPintar(q, v, t - p.no_video, fade, G, ctx);
}
// segurando "sem o ajuste", mexendo num controle ou a cor gravada
const pvSolto = p => [PV.semAjuste, PV.aoVivo].find(x => x?.tex && x.cena === pvCena(p));
const pvVinheta = p => (pvSolto(p) || p).vinheta;
// um take no lugar dele: a tela inteira ou, com 3 takes juntos, a faixa que começa em p.y e tem p.h de altura. Com `alvo`, na
// textura dele, sem o escurecimento das bordas
function pvPintar(p, v, tau, fade, G, ctx, alvo = null) {
  const d = PV.d, cv = $("#pv-canvas"), H = d.saida[1], hf = p.h || H;
  const y0 = Math.round((p.y || 0) / H * cv.height), alt = Math.round(((p.y || 0) + hf) / H * cv.height) - y0;
  // o take que entra girado: as contas no quadro já girado (largura e altura trocadas), e quem lê a versão leve gira de volta
  const quarto = Math.sign(p.recorte.girar || 0), [vw, vh] = quarto ? [v.videoHeight, v.videoWidth] : [v.videoWidth, v.videoHeight];
  const fonte = pvFonte(p, pvSrc(p, tau), vw, vh, tau), giro = (p.giro || 0) * Math.PI / 180;
  if (!G) {   // sem WebGL: sem a cor (o aviso aparece em pv-info)
    ctx.globalAlpha = 1;
    const k = cv.width / (fonte[2] * vw);
    ctx.save();
    ctx.beginPath(); ctx.rect(0, y0, cv.width, alt); ctx.clip();
    ctx.translate(cv.width / 2, y0 + alt / 2); ctx.rotate(-giro); ctx.scale(k, k);
    ctx.translate(-(fonte[0] + fonte[2] / 2) * vw, -(fonte[1] + fonte[3] / 2) * vh);
    if (quarto > 0) { ctx.translate(vw, 0); ctx.rotate(Math.PI / 2); }
    else if (quarto < 0) { ctx.translate(0, vh); ctx.rotate(-Math.PI / 2); }
    ctx.drawImage(v, 0, 0);
    ctx.restore();
    if (fade < 1) { ctx.fillStyle = `rgba(0,0,0,${1 - fade})`; ctx.fillRect(0, y0, cv.width, alt); }
    return;
  }
  const { gl, u, tex } = G;
  gl.bindFramebuffer(gl.FRAMEBUFFER, alvo?.fb || null);
  if (alvo) gl.viewport(0, 0, alvo.w, alvo.h);
  else gl.viewport(0, cv.height - y0 - alt, cv.width, alt);
  gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, v);
  const n = d.tabela_n;
  const solta = pvSolto(p);       // enquanto a cor nova não chega, a que estava antes
  let lut = solta?.tex || PV.luts.get(p.cor);
  if (!lut) { pvTabela(p.cor); lut = PV.luts.get(p.corAntes) || pvIdentidade(n); }
  gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_3D, lut);
  gl.uniform4f(u.fonte, ...fonte);
  gl.uniform4f(u.giro, Math.cos(giro), Math.sin(giro), vw, vh);
  gl.uniform1f(u.quarto, quarto);
  gl.uniform2f(u.tela, d.saida[0], hf);
  gl.uniform1f(u.n, n); gl.uniform1f(u.vinheta, alvo ? 0 : pvVinheta(p)); gl.uniform1f(u.fade, fade);
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
}
// as legendas e o avião da abertura: cada uma vem como uma folha com os quadros do render, e `indices` diz qual está na
// tela em cada quadro do vídeo. Só pinta de novo quando o quadro muda
function pvLegendas(t, fade) {
  const d = PV.d, cv = $("#pv-legenda"), agora = [];
  for (const l of d.legendas || []) {
    const k = Math.floor((t - l.inicio) * d.fps_v + 0.01), img = PV.folhas.get(l.chave);
    if (k >= 0 && k < l.indices.length && img?.naturalWidth) agora.push([l, l.indices[k], img]);
  }
  cv.hidden = !agora.length;
  cv.style.opacity = fade;
  const visto = agora.map(([l, i]) => `${l.chave}:${i}`).join();
  if (!agora.length || visto === PV.legVisto) return;
  PV.legVisto = visto;
  const [w, h] = agora[0][0].tela;
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
  const ctx = cv.getContext("2d");
  ctx.clearRect(0, 0, w, h);
  for (const [l, i, img] of agora) ctx.drawImage(img, i % l.colunas * l.w, Math.floor(i / l.colunas) * l.h, l.w, l.h, 0, l.y, l.w, l.h);
}
function pvFolhas(d) {
  const usadas = new Set((d.legendas || []).map(l => l.chave));
  for (const k of [...PV.folhas.keys()]) if (!usadas.has(k)) PV.folhas.delete(k);
  for (const k of usadas) {
    if (PV.folhas.has(k)) continue;
    const img = new Image();
    img.onload = () => { if (PV.d && !PV.tocando) pvLegendas(PV.t, pvFade(PV.t)); };
    img.src = `/api/previa/legenda?chave=${k}`;
    PV.folhas.set(k, img);
  }
  PV.legVisto = null;
}
function pvLimpar() {
  const G = pvGl();
  if (G) { G.gl.clearColor(0.06, 0.06, 0.07, 1); G.gl.clear(G.gl.COLOR_BUFFER_BIT); }
  else { const c = $("#pv-canvas").getContext("2d"); c.fillStyle = "#101012"; c.fillRect(0, 0, 9999, 9999); }
}

// ------------------------------------------------------------------ montar e atualizar
function pvParametros() {
  const o = { pasta: E.pasta, formato: E.formato, recorte: E.recorte || "", ...opcoesCor(),
    titulo: $("#m-titulo").value.trim(), subtitulo: $("#m-subtitulo").value.trim(), modelo_titulo: $("#m-modelo_titulo").value,
    marca: $("#m-marca").checked && !$("#m-marca").disabled ? 1 : 0,
    vinheta: $("#m-vinheta").checked && !$("#m-vinheta").disabled ? 1 : 0, sem_fade: $("#m-sem_fade").checked ? 1 : 0,
    final_tracado: finalTracado() ? 1 : "" };
  return new URLSearchParams(o).toString();
}
// pede a prévia de novo (storyboard, cor, título…) e continua do mesmo ponto, ou de PV.alvo ({n: plano, nele, legenda})
function pvAtualizar({ atraso = 120 } = {}) {
  clearTimeout(PV.tAtualizar);
  PV.tAtualizar = setTimeout(async () => {
    const p = E.sb?.plano;
    if (!p || !E.pasta) { pvFechar(); return; }
    const n = ++PV.pedido;
    $("#pv-col").classList.add("atualizando");
    try {
      const d = await api(`/api/previa?${pvParametros()}`);
      if (n !== PV.pedido) return;
      pvAbrir(d);
    } catch (e) {
      if (n !== PV.pedido) return;
      pvMensagem(e.message, true);
    } finally { if (n === PV.pedido) $("#pv-col").classList.remove("atualizando"); }
  }, atraso);
}
function pvMensagem(txt, fixo = false) {
  const m = $("#pv-msg");
  m.hidden = !txt; m.textContent = txt || ""; m.dataset.tipo = fixo ? "fixo" : "";
}
function pvFechar() {
  PV.pedido++;
  if (PV.tocando) pvTocar(false);
  PV.d = null; PV.sel = null;
  $("#pv-col").hidden = true;
  $("#sb-fita").hidden = $("#sb-conferencia").hidden = $("#sb-painel").hidden = true;
  clearTimeout(PV.poll);
}

// a cor que estava em cada plano fica até a nova chegar: trocar de look ou mexer na cor não pisca
function pvCores(antes, d) {
  const takes = pvTakes(d), eram = antes ? pvTakes(antes) : [];
  for (const p of takes) {
    const a = eram.find(x => x.n === p.n && x.faixa === p.faixa && x.cena === p.cena);
    p.corAntes = !a || PV.luts.has(a.cor) ? a?.cor : a.corAntes;
  }
  const usadas = new Set(takes.map(p => p.cor)), ficam = new Set([...usadas, ...takes.map(p => p.corAntes)]);
  if (PV.gl) for (const [k, t] of PV.luts) if (!ficam.has(k)) { PV.gl.gl.deleteTexture(t); PV.luts.delete(k); }
  for (const c of usadas) pvTabela(c);
  if (PV.aoVivo?.gravada) pvSolta();
  pv("ccLooks");        // "o do vídeo (…)" no painel da cena
}
const pvPecaSemCor = p => ({ ...p, cor: 0, vinheta: 0, corAntes: 0, faixas: p.faixas?.map(pvPecaSemCor) });
const pvSemCor = d => JSON.stringify({ ...d, pecas: d.pecas.map(pvPecaSemCor) });

function pvAbrir(d) {
  const antes = PV.d, eraTocando = PV.tocando;
  if (antes && pvSemCor(antes) === pvSemCor(d)) {   // só a cor mudou: troca as tabelas sem parar nem reposicionar o vídeo
    PV.d = d;
    pvCores(antes, d);
    if (PV.alvo && !PV.tocando) {
      const p = d.pecas.find(x => x.n === PV.alvo.n);
      if (p && !(PV.t >= p.no_video && PV.t < p.no_video + p.duracao)) pvIr(p.no_video + 0.01, false);
    }
    PV.alvo = null;
    pvRedesenhar();
    return;
  }
  if (eraTocando) { PV.t = pvTempo(); PV.tocando = false; PV.mus.pause(); PV.vids.forEach(pvPausar); }
  PV.d = d;
  const [W, H] = d.saida;
  PV.escala = Math.min(1, 960 / Math.max(W, H));
  const cv = $("#pv-canvas"), col = $("#pv-col");
  col.hidden = false;
  col.classList.toggle("horiz", W > H);
  $("#pv").style.aspectRatio = `${W} / ${H}`;
  const cw = Math.round(W * PV.escala), ch = Math.round(H * PV.escala);
  if (cv.width !== cw || cv.height !== ch) { cv.width = cw; cv.height = ch; }
  // camadas: título (PNG do tamanho do vídeo) e marca, na posição do render
  const ti = $("#pv-titulo"), ma = $("#pv-marca");
  ti.hidden = !d.titulo; if (d.titulo) ti.src = arq(d.titulo.rel);
  pvFolhas(d);
  ma.hidden = !d.marca;
  if (d.marca) {
    ma.src = arq(d.marca.rel);
    Object.assign(ma.style, { left: `${d.marca.x / W * 100}%`, top: `${d.marca.y / H * 100}%`, width: `${d.marca.w / W * 100}%` });
  }
  // zonas seguras (só 9:16)
  const z = E.inicio?.zona_916 || { topo: 0.14, base: 0.35, lados: 0.06, botoes: 0.15 };
  const so916 = H / W > 1.6;
  $("#pv-zonas-ctl").hidden = !so916;
  $("#pv").classList.toggle("on", so916 && $("#pv-zonas").checked);
  Object.assign($("#pv .z.topo").style, { height: `${z.topo * 100}%` });
  Object.assign($("#pv .z.base").style, { height: `${z.base * 100}%` });
  Object.assign($("#pv .z.botoes").style, { width: `${z.botoes * 100}%`, top: "45%", bottom: `${z.base * 100}%` });
  // música
  const url = `/api/musica/audio?caminho=${enc(d.musica.caminho)}`;
  if (PV.musUrl !== url) { PV.musUrl = url; PV.semMusica = false; PV.mus.src = url; }
  if (PV.gl === null) pvGl();
  pvCores(antes, d);
  pvInfo();
  pvCalibrar();
  renderFita(); renderConferencia();
  // continua do mesmo ponto; depois de mexer num plano, mostra ele (1 s antes, para ver o corte; no zoom e no nível, ele mesmo)
  let t = antes ? PV.t : 0;
  if (PV.alvo) {
    const p = d.pecas.find(x => x.n === PV.alvo.n);
    if (p && !(t >= p.no_video && t < p.no_video + p.duracao)) t = Math.max(0, p.no_video + (PV.alvo.nele ? 0.01 : p.n > 1 ? -1 : 0));
    // escreveu uma legenda: para onde ela já está inteira na tela
    const l = PV.alvo.legenda && !eraTocando && d.legendas.find(x => x.n === PV.alvo.n), k = l && (t - l.inicio) * d.fps_v / l.indices.length;
    if (l && !(k > 0.5 && k < 0.8)) t = l.inicio + l.indices.length * 0.6 / d.fps_v;
    PV.alvo = null;
  }
  pvMensagem("");
  pvIr(Math.min(t, d.duracao - 0.05), eraTocando);
  if (d.faltam.length) pvAcompanharProxies();
  if (PV.sel && !d.pecas.some(p => p.n === PV.sel)) pvSelecionar(null);
}

function pvInfo() {
  const d = PV.d, info = [];
  if (PV.gl === false) info.push("⚠ este navegador não tem WebGL 2: a prévia mostra sem a cor do vídeo.");
  const v = Object.entries(d.vinhetas || {});
  const nome = { abertura: "a abertura", encerramento: "o encerramento", tracado: "o traçado do voo no final" };
  const txt = v.map(([k, s]) => `${nome[k]} (${fmtS(s)})`).join(" e ");
  if (v.length) info.push(`${txt[0].toUpperCase() + txt.slice(1)} entra${v.length > 1 ? "m" : ""} no vídeo gerado; a prévia não mostra.`);
  if (d.faltam.length) info.push(`<span class="alerta">Preparando as versões leves: faltam ${d.faltam.length} de ${new Set(pvTakes(d).map(p => p.arquivo)).size} takes.</span>`);
  $("#pv-info").innerHTML = info.join("<br>");
}
// takes sem versão leve: a fila do servidor faz, os do storyboard primeiro; a prévia se completa sozinha
function pvAcompanharProxies() {
  clearTimeout(PV.poll);
  PV.poll = setTimeout(async () => {
    const d = PV.d; if (!d || !d.faltam.length) return;
    try {
      const r = await api("/api/previa/proxies", { pasta: E.pasta, arquivos: d.faltam, pedir: false });
      if (PV.d !== d) return;
      let mudou = false;
      for (const p of [...d.pecas, ...d.pecas.flatMap(x => x.faixas || [])]) if (!p.proxy && r.prontos[p.arquivo]) { p.proxy = r.prontos[p.arquivo]; mudou = true; }
      d.faltam = d.faltam.filter(a => !r.prontos[a]);
      pvInfo();
      if (r.pausada && d.faltam.length) $("#pv-info").innerHTML += "<br>(a fila espera a tarefa atual terminar)";
      if (r.erros?.length) $("#pv-info").innerHTML += `<br><span class="alerta">${esc(r.erros[0])}</span>`;
      if (mudou) pvCalibrar();
      if (mudou && !PV.tocando) pvIr(PV.t, false);
      if (d.faltam.length) pvAcompanharProxies();
    } catch { pvAcompanharProxies(); }
  }, 1500);
}

// ------------------------------------------------------------------ controles, fita e storyboard
function pvRelogio(t) {
  $("#pv-tempo").textContent = `${fmtT(t)} / ${fmtT(PV.d.duracao)}`;
  const c = $("#sb-fita .cursor");
  if (c) c.style.left = `${t / PV.d.duracao * 100}%`;
}
function pvControles() {
  const d = PV.d; if (!d) return;
  const p = d.pecas[PV.k] || d.pecas[0];
  $("#pv-play").textContent = PV.tocando ? "❚❚ pausar" : "▶ tocar";
  $("#pv-peca").textContent = `plano ${String(p.n).padStart(2, "0")} de ${d.pecas.length} · ${p.ilusao ? `${ilNome(p.ilusao).toLowerCase()}: ` : ""}${p.faixas ? p.faixas.map(q => q.cena).join(" + ") : `${p.cena} · ${p.curto}`}`
    + ` · ${fmtS(p.duracao)}` + (p.rampa > 1 ? " · speed ramp" : (p.fator < 0.999 ? ` · ${p.fator.toFixed(2).replace(".", ",")}x` : "")) + (p.zoom ? " · zoom lento" : "") + (pvPartes(p).some(q => q.giro) ? " · nivelado" : "");
  $$("#sb-planos .sb-plano").forEach(el => el.classList.toggle("atual", +el.dataset.n === p.n));
  $$("#sb-fita .ft").forEach(el => el.classList.toggle("atual", +el.dataset.n === p.n));
  pvRelogio(PV.t);
}
// a fita: os planos na proporção da duração; clicar toca dali
function renderFita() {
  const d = PV.d, f = $("#sb-fita");
  const ruins = new Set((d.conferencia || []).filter(c => c.ok === false && c.n != null).map(c => c.n));
  f.hidden = false;
  f.innerHTML = d.pecas.map(p => {
    const imgs = pvPartes(p).map(q => girada(miniatura(q.arquivo, q.inicio + q.dur_fonte / 2), q.recorte.girar)), img = p.ilusao ? ilFundo(p.n, imgs[0]) : p.faixas || !imgs[0] ? "" : `url('${imgs[0]}')`;
    return `<div class="ft${p.travado ? " travado" : ""}${ruins.has(p.n) ? " ruim" : ""}${p.papel ? " " + p.papel : ""}" data-n="${p.n}"
      style="flex-grow:${p.duracao.toFixed(3)};${img ? `background-image:${img}` : ""}"
      title="plano ${String(p.n).padStart(2, "0")} · ${pvPartes(p).map(q => q.cena).join(" + ")} · ${fmtS(p.duracao)}${p.travado ? " · travado" : ""}${ruins.has(p.n) ? " · tem aviso" : ""}">${p.faixas && !p.ilusao ? tresImagens(imgs, p.faixas.map(pvAltura)) : ""}<span>${p.n}</span></div>`;
  }).join("") + '<div class="cursor"></div>';
  f.onclick = ev => {
    const r = f.getBoundingClientRect();
    pvIr((ev.clientX - r.left) / r.width * PV.d.duracao, true);
  };
  pvControles();
}
// o que conferir antes de gerar (dronetools/revisao.py): o que vale arrumar leva ao plano
function renderConferencia() {
  const el = $("#sb-conferencia"), lista = PV.d.conferencia || [];
  const ruins = lista.filter(c => c.ok === false), info = lista.filter(c => c.ok === null), bons = lista.filter(c => c.ok === true);
  el.hidden = !lista.length;
  el.classList.toggle("tem-ruim", !!ruins.length);
  const item = (c, cls) => `<li class="${cls}">${c.n != null ? `<button data-n="${c.n}" title="ver na prévia e escolher outra cena">${esc(c.texto)}</button>` : esc(c.texto)}</li>`;
  el.innerHTML = `<b>${ruins.length ? `Antes de gerar: ${ruins.length} ponto${ruins.length > 1 ? "s" : ""} para olhar` : "Conferência: pode gerar"}</b>
    <ul>${ruins.map(c => item(c, "ruim")).join("")}${info.map(c => item(c, "info")).join("")}${bons.filter(c => c.tipo !== "geral").map(c => item(c, "bom")).join("")}</ul>`;
  $$("button[data-n]", el).forEach(b => b.onclick = () => { const n = +b.dataset.n; pvSelecionar(n); pvIrPlano(n, true); });
  pv("lgMostrar");      // o aviso de legenda sem tempo também aparece no painel do plano
}
function pvIrPlano(n, tocar = false) {
  const p = PV.d?.pecas.find(x => x.n === n);
  if (p) pvIr(p.no_video + 0.01, tocar);
}

// ------------------------------------------------------------------ candidatas à vista (2.3)
// selecionar um plano abre o painel dele (editar.js) com as cenas que cabem: passar o mouse toca, clicar troca
async function pvSelecionar(n) {
  const outro = PV.selVisto !== n;
  PV.sel = PV.selVisto = n;
  $$("#sb-planos .sb-plano").forEach(el => el.classList.toggle("sel", +el.dataset.n === n));
  const box = $("#sb-candidatas");
  const pl = n == null ? null : E.sb?.plano?.planos.find(x => x.n === n);
  if (outro) PV.faixa = pl?.ilusao ? 0 : 1;     // o take do plano
  pv("edPainel", pl);
  if (!pl) { box.innerHTML = ""; return; }
  const faixa = takeDe(pl).faixa;    // com 3 takes juntos, a lista é a do take escolhido
  // depois de uma edição no mesmo plano, a lista antiga fica até a nova chegar (sem piscar)
  if (outro || !$(".cand-lista", box)) box.innerHTML = '<div class="mudo cand-topo">Trocar por:</div><div class="cand-lista"><div class="mudo">carregando…</div></div>';
  const pedido = PV.candPedido = (PV.candPedido || 0) + 1;
  let r;
  try { r = await api(`/api/plano/sugestoes?pasta=${enc(E.pasta)}&formato=${E.formato}&recorte=${enc(E.recorte)}&n=${n}&faixa=${faixa ?? ""}`); }
  catch (e) { $(".cand-lista", box).innerHTML = `<div class="vazio">${esc(e.message)}</div>`; return; }
  if (PV.sel !== n || pedido !== PV.candPedido) return;
  const lista = $(".cand-lista", box);
  lista.innerHTML = r.cenas.length ? "" : '<div class="vazio">Nenhuma outra cena tem material para esta duração.</div>';
  const fi = infoFmt(E.formato);
  lista.style.setProperty("--asp", recortado(E.formato) && (pl.ilusao ? pl.ilusao.tipo === "virada" : !pl.faixas) ? `${fi.largura} / ${fi.altura}` : "16 / 9");   // a proporção do vídeo ou da faixa
  for (const c of r.cenas) {
    const b = document.createElement("button");
    b.className = "tr-cena" + (c.selecionada ? "" : " fora") + (c.usada ? " usada" : "") + (c.sugerida ? " sugerida" : "");
    const img = c.miniatura ? girada(arq("_saida/triagem/" + c.miniatura), c.girar) : "";
    b.innerHTML = `<div class="img" style="background-image:url('${img}')">
        <span class="nota">${c.nota.toFixed(1)}</span>${c.estrela ? '<span class="tag">★</span>' : ""}
        ${c.sugerida ? '<span class="sug">sugerida</span>' : ""}
        <span class="ic proibe" role="button" title="não usar esta cena: marca ⛔ na triagem (fica fora de todas as gerações)">⛔</span></div>
      <div><b>${c.id}</b> <span class="mudo">${curto(c.arquivo)} · ${c.duracao.toFixed(1)}s</span></div>
      <div class="mudo">${esc(c.manobra || "")}${c.girar ? ` · <span title="a câmera olhou reto para baixo: entra girada 90°, inteira">entra girada</span>` : ""}${c.corre ? ` · <span class="alerta" title="só uma tira da altura dele aparece na faixa, e a imagem sobe ou desce depressa">corre na faixa</span>` : ""}${c.usada ? " · já no vídeo" : ""}${c.selecionada ? "" : (E.sb?.plano?.recorte ? " · fora do recorte" : " · fora da seleção")}${c.saiu ? " · já passou por este plano" : ""}${c.vista ? ` · <span class="alerta" title="mostra quase o mesmo que o plano ${String(c.vista).padStart(2, "0")}">vista do plano ${String(c.vista).padStart(2, "0")}</span>` : ""}</div>
      ${c.sugerida ? `<div class="motivo">${esc(c.motivo)}</div>` : ""}`;
    b.onclick = async () => {
      if (PV.tocando) pvTocar(false);
      PV.alvo = { n };
      await editarPlano({ acao: "trocar", n, cena: c.id, faixa });
    };
    $(".proibe", b).onclick = async ev => {
      ev.stopPropagation();
      const cena = E.voo?.triagem?.cenas?.find(x => x.id === c.id);
      const ok = cena ? await editarCena(cena, { nunca: true })
        : await api("/api/triagem/cena", { pasta: E.pasta, id: c.id, nunca: true }).then(() => true, e => { aviso(e.message); return false; });
      if (ok) { b.remove(); aviso(`${c.id} marcada ⛔: não entra mais em nenhuma geração (libere na Triagem).`, "info", 4000); }
    };
    pvPassarMouse(b, c, pl);
    lista.appendChild(b);
  }
}
// passar o mouse toca a cena: a versão leve, se já existe; senão as miniaturas de 1 em 1 s
function pvPassarMouse(b, c, pl) {
  const box = $(".img", b);
  let timer = 0, vid = null;
  const ini = c.inicio, fim = Math.min(c.fim, c.inicio + Math.max(pl.dur_saida, 2));
  b.onmouseenter = () => {
    if (c.proxy) {
      vid = document.createElement("video");
      Object.assign(vid, { muted: true, playsInline: true, src: arq(c.proxy.rel, c.proxy.v) });
      vid.className = "cand-video";
      vid.addEventListener("loadedmetadata", () => { vid.currentTime = ini; vid.play().catch(() => {}); });
      vid.addEventListener("timeupdate", () => { if (vid.currentTime >= fim) vid.currentTime = ini; });
      box.appendChild(vid);
      return;
    }
    let t = ini;
    timer = setInterval(() => {
      const m = miniatura(c.arquivo, t);
      if (m) box.style.backgroundImage = `url('${m}')`;
      t = t + 1 > fim ? ini : t + 1;
    }, 350);
  };
  b.onmouseleave = () => {
    clearInterval(timer);
    if (vid) { vid.pause(); vid.removeAttribute("src"); vid.load(); vid.remove(); vid = null; }
    if (c.miniatura) box.style.backgroundImage = `url('${arq("_saida/triagem/" + c.miniatura)}')`;
  };
}

// ------------------------------------------------------------------ ligações
$("#pv-play").onclick = () => pvTocar();
$("#pv").onclick = () => pvTocar();
$("#pv-zonas").checked = guardado("zonas", true);
$("#pv-zonas").onchange = e => { guardar("zonas", e.target.checked); $("#pv").classList.toggle("on", e.target.checked); };
document.addEventListener("keydown", ev => {
  if (ev.code !== "Space" || !PV.d || !$("#aba-montar").classList.contains("ativa")) return;
  if (ev.target.closest("input, select, textarea, button, dialog")) return;
  ev.preventDefault(); pvTocar();
});
// título, marca, vinheta e fade mudam a prévia na hora
for (const id of ["m-titulo", "m-subtitulo"]) $("#" + id).addEventListener("input", () => PV.d && pvAtualizar({ atraso: 500 }));
for (const id of ["m-modelo_titulo", "m-marca", "m-vinheta", "m-sem_fade", "m-final_tracado"]) $("#" + id).addEventListener("change", () => PV.d && pvAtualizar({ atraso: 0 }));
