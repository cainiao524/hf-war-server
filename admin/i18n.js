"use strict";

const INTERFACE_LANGUAGES = ["zh-CN", "zh-TW", "en"];
const INTERFACE_LANGUAGE_KEY = "hfwarInterfaceLanguage";
let interfaceLanguage = "zh-CN";
try {
  const saved = localStorage.getItem(INTERFACE_LANGUAGE_KEY) || localStorage.getItem("hfwarNameLanguage");
  if (INTERFACE_LANGUAGES.includes(saved)) interfaceLanguage = saved;
} catch (_) { /* The tab can run with storage disabled. */ }

function setInterfaceLanguage(language) {
  if (!INTERFACE_LANGUAGES.includes(language)) return;
  interfaceLanguage = language;
  try { localStorage.setItem(INTERFACE_LANGUAGE_KEY, language); } catch (_) { /* Optional preference. */ }
}

function uiText(source, ...values) {
  if (Array.isArray(source)) {
    source = source.map((part, index) => index ? "{" + (index - 1) + "}" + part : part).join("");
  }
  const entry = Object.hasOwn(UI_MESSAGES, source) ? UI_MESSAGES[source] : null;
  const message = interfaceLanguage === "zh-CN" || !entry ? source : entry[interfaceLanguage === "en" ? 0 : 1];
  return values.length ? message.replace(/\{(\d+)\}/g, (slot, index) => index in values ? String(values[index]) : slot) : message;
}

const LOCALIZED_ATTRIBUTES = ["title", "placeholder", "aria-label", "alt"];
function capturePageLabels() {
  const labels = [];
  const text = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_TEXT);
  while (text.nextNode()) {
    const node = text.currentNode;
    const source = node.data.trim();
    if (!source || !Object.hasOwn(UI_MESSAGES, source)) continue;
    const offset = node.data.indexOf(source);
    const before = node.data.slice(0, offset);
    const after = node.data.slice(offset + source.length);
    labels.push(() => { node.data = before + uiText(source) + after; });
  }
  for (const element of document.querySelectorAll(LOCALIZED_ATTRIBUTES.map((attr) => "[" + attr + "]").join(","))) {
    for (const attr of LOCALIZED_ATTRIBUTES) {
      const source = element.getAttribute(attr);
      if (Object.hasOwn(UI_MESSAGES, source)) labels.push(() => element.setAttribute(attr, uiText(source)));
    }
  }
  return labels;
}

const staticPageLabels = typeof document === "undefined" ? [] : capturePageLabels();
function localizePageLabels() {
  document.documentElement.lang = interfaceLanguage;
  for (const update of staticPageLabels) update();
}

function serverPattern(source) {
  const slots = [];
  const escape = (text) => text.replace(/[.*+?^$(){}|[\]\\]/g, "\\$&");
  const pattern = source.split(/\{(\d+)\}/).map((part, index) => {
    if (!(index % 2)) return escape(part);
    slots.push(Number(part));
    return "(.+?)";
  }).join("");
  return { source, slots, pattern: new RegExp("^" + pattern + "$", "s"), specificity: source.replace(/\{\d+\}/g, "").length };
}

const serverPatterns = [
  ...SERVER_MESSAGE_TEMPLATES.map(serverPattern),
  ...Object.keys(SERVER_ENGLISH_ERRORS).filter((source) => /\{\d+\}/.test(source)).map(serverPattern),
].sort((a, b) => b.specificity - a.specificity);

function serverMessageText(source, ...args) {
  if (interfaceLanguage !== "en" && Object.hasOwn(SERVER_ENGLISH_ERRORS, source)) {
    const message = SERVER_ENGLISH_ERRORS[source][interfaceLanguage === "zh-TW" ? 1 : 0];
    return message.replace(/\{(\d+)\}/g, (slot, index) => args[index] ?? slot);
  }
  return uiText(source, ...args);
}

function localizedServerMessage(value) {
  const message = String(value ?? "");
  if (!message) return message;
  if (Object.hasOwn(UI_MESSAGES, message) || Object.hasOwn(SERVER_ENGLISH_ERRORS, message)) return serverMessageText(message);
  for (const { source, slots, pattern } of serverPatterns) {
    const match = pattern.exec(message);
    if (!match) continue;
    const args = [];
    slots.forEach((slot, index) => {
      const argument = match[index + 1];
      args[slot] = argument === message ? argument : localizedServerMessage(argument);
    });
    return serverMessageText(source, ...args);
  }
  for (const source of SERVER_MESSAGE_PREFIXES) {
    if (message.startsWith(source)) return uiText(source) + localizedServerMessage(message.slice(source.length));
  }
  if (message.includes("；")) return message.split("；").map(localizedServerMessage).join(interfaceLanguage === "en" ? "; " : "；");
  return message;
}

function localizedNotices(notices) {
  return (notices || []).map(localizedServerMessage).join(interfaceLanguage === "en" ? "; " : "；");
}
