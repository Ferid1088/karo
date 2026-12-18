/* Übersetzt Texte, die Skripte erst nach dem Laden einfügen (Status- und
   Fehlermeldungen). Die Seite selbst übersetzt der Server schon beim Ausliefern;
   dieses Skript wird nur bei Englisch geladen und nutzt dasselbe Wörterbuch
   (/sprache/woerterbuch.json). Nichts wird nach außen geschickt. */
(function () {
  'use strict';
  var fest = null, muster = [];
  var UEBERSPRINGEN = {SCRIPT: 1, STYLE: 1, TEXTAREA: 1, INPUT: 1, CODE: 1, PRE: 1, NOSCRIPT: 1};
  var ATTRIBUTE = ['title', 'aria-label', 'placeholder', 'alt', 'data-label'];

  function maskiere(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }

  function uebersetze(text) {
    var kern = text.replace(/\s+/g, ' ').trim();
    if (!kern || !/[A-Za-z\u00c4\u00d6\u00dc\u00e4\u00f6\u00fc\u00df]/.test(kern)) return text;
    var ziel = fest[kern], i, m, k;
    if (ziel === undefined) {
      for (i = 0; i < muster.length; i++) {
        m = muster[i][0].exec(kern);
        if (m && muster[i][2] && m.slice(1).some(function (g) { return /[A-Za-z\u00c4\u00d6\u00dc\u00e4\u00f6\u00fc\u00df]{4,}/.test(g); })) continue;
        if (m) {
          ziel = muster[i][1];
          for (k = 1; k < m.length; k++) ziel = ziel.replace('{}', m[k]);
          break;
        }
      }
    }
    if (ziel === undefined) return text;
    var links = text.match(/^\s*/)[0], rechts = text.match(/\s*$/)[0];
    return links + ziel + rechts;
  }

  function ausgenommen(knoten) {
    for (var e = knoten.nodeType === 3 ? knoten.parentNode : knoten; e; e = e.parentNode) {
      if (e.nodeType !== 1) continue;
      if (UEBERSPRINGEN[e.tagName] || e.classList.contains('kchat-verlauf') ||
          e.hasAttribute('data-nicht-uebersetzen') || e.hasAttribute('contenteditable')) return true;
    }
    return false;
  }

  function textknoten(k) {
    if (ausgenommen(k)) return;
    var neu = uebersetze(k.nodeValue);
    if (neu !== k.nodeValue) k.nodeValue = neu;
  }

  function element(el) {
    if (el.nodeType !== 1 || ausgenommen(el)) return;
    ATTRIBUTE.forEach(function (a) {
      var w = el.getAttribute && el.getAttribute(a);
      if (w) { var n = uebersetze(w); if (n !== w) el.setAttribute(a, n); }
    });
    var w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, null), t;
    while ((t = w.nextNode())) textknoten(t);
    var kinder = el.querySelectorAll ? el.querySelectorAll('[title],[aria-label],[placeholder],[alt]') : [];
    for (var i = 0; i < kinder.length; i++) element(kinder[i]);
  }

  function starten() {
    new MutationObserver(function (liste) {
      liste.forEach(function (m) {
        if (m.type === 'characterData') textknoten(m.target);
        else if (m.type === 'attributes') element(m.target);
        else m.addedNodes.forEach(function (n) { n.nodeType === 3 ? textknoten(n) : element(n); });
      });
    }).observe(document.documentElement, {
      childList: true, subtree: true, characterData: true,
      attributes: true, attributeFilter: ATTRIBUTE
    });
  }

  fetch('/sprache/woerterbuch.json', {credentials: 'same-origin'})
    .then(function (r) { return r.json(); })
    .then(function (d) {
      fest = d.fest || {};
      muster = (d.muster || []).map(function (p) {
        var luft = (p[0].replace(/\{\}/g, '').match(/[A-Za-z\u00c4\u00d6\u00dc\u00e4\u00f6\u00fc\u00df]/g) || []).length <= 3;
        return [new RegExp('^' + p[0].split('{}').map(maskiere).join('(.*?)') + '$'), p[1], luft];
      }).sort(function (a, b) { return b[0].source.length - a[0].source.length; });
      starten();
    })
    .catch(function () { /* ohne Wörterbuch bleibt es Deutsch */ });
})();
