"use strict";
const statusLine = document.querySelector("#state");
const button = document.querySelector("button");
const form = document.querySelector("form");
function extract(text) {
  if (!text.includes("#")) return text.trim();
  return new URLSearchParams(text.slice(text.indexOf("#") + 1)).get("code") || "";
}
async function connect(code) {
  button.disabled = true;
  statusLine.textContent = "正在连接电脑上的工作台…";
  try {
    const response = await fetch("/mobile/session", {method:"POST", headers:{"Content-Type":"text/plain"}, body:code});
    if (!response.ok) throw new Error((await response.json()).error);
    location.replace("/");
  } catch (error) {
    statusLine.textContent = error.message || "连接失败，请重新扫码。";
    button.disabled = false;
  }
}
form.addEventListener("submit", event => {
  event.preventDefault();
  connect(extract(document.querySelector("#input").value));
});
if (location.hash) {
  const code = extract(location.hash);
  history.replaceState(null, "", "/connect");
  if (code) connect(code);
}
