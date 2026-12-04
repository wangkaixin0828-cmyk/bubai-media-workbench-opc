"use strict";
const message = document.getElementById("status");
const choices = document.getElementById("connections");
const actions = ["refresh", "rotate", "stop"];
function display(state) {
  choices.replaceChildren();
  document.getElementById("stop").disabled = !state.enabled;
  message.textContent = state.message || (state.enabled ? "请用手机浏览器打开。" : "手机访问已关闭。");
  for (const item of state.connections) {
    const box = document.createElement("section");
    const title = document.createElement("h2");
    title.textContent = item.label + " · " + item.address;
    const qr = document.createElement("img");
    qr.alt = item.label + " 的手机连接二维码";
    qr.src = item.qr;
    qr.width = 220;
    const line = document.createElement("p");
    const link = document.createElement("input");
    link.value = item.link;
    link.readOnly = true;
    link.setAttribute("aria-label", "手机配对链接");
    const copy = document.createElement("button");
    copy.textContent = "复制链接";
    copy.type = "button";
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(link.value);
        message.textContent = "链接已复制。可在自己的手机浏览器中打开。";
      } catch {
        link.focus();
        link.select();
        message.textContent = "已选中链接，请按 Ctrl+C 复制。";
      }
    };
    line.append(link, " ", copy);
    box.append(title, qr, line);
    choices.append(box);
  }
}
async function request(action) {
  let options = {cache: "no-store"};
  if (action !== "status") {
    const session = await (await fetch("/api/session", options)).json();
    options = {method:"POST", headers:{"Content-Type":"application/json", "X-Workbench-Token":session.csrf}, body:"{}"};
  }
  const response = await fetch("/api/mobile/" + action, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "操作失败，请重试。");
  display(result);
}
async function run(action) {
  for (const id of actions) document.getElementById(id).disabled = true;
  try {
    await request(action);
  } catch (error) {
    message.textContent = error.message;
  } finally {
    document.getElementById("refresh").disabled = false;
    document.getElementById("rotate").disabled = false;
    document.getElementById("stop").disabled = !choices.childElementCount;
  }
}
for (const id of actions) document.getElementById(id).onclick = () => {
  if (id === "rotate" && !window.confirm("重设后，已配对的手机需要重新扫码。继续吗？")) return;
  run(id);
};
run("status");
