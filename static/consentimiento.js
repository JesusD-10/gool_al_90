const preferencia = document.cookie.match(/(?:^|; )gool_anuncios=(si|no)(?:;|$)/)?.[1];
(window.adsbygoogle = window.adsbygoogle || []).requestNonPersonalizedAds = preferencia === "si" ? 0 : 1;
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("ins.adsbygoogle").forEach(() => window.adsbygoogle.push({}));
  const aviso = document.querySelector("#consentimiento");
  aviso.hidden = Boolean(preferencia);
  document.querySelector("#preferencias").onclick = () => { aviso.hidden = false; aviso.querySelector("button").focus(); };
  aviso.querySelectorAll("button").forEach(boton => boton.onclick = () => {
    document.cookie = "gool_anuncios=" + boton.dataset.eleccion + "; Path=/; Max-Age=15552000; SameSite=Lax" + (location.protocol === "https:" ? "; Secure" : "");
    location.reload();
  });
});
