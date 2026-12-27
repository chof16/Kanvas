// Markdown (a small, safe subset) ---------------------------------------------------

function inlineMd(src) {
  // URLs may hold parentheses in balanced pairs, nested two deep, as in https://en.wikipedia.org/wiki/Foo_(bar).
  // Images are links like the others, so nothing loads from the network. Only the board's own images show.
  const re = /`([^`]+)`|(!?\[)|(https?:\/\/(?:[^\s<>()]|\((?:[^\s<>()]|\([^\s<>()]*\))*\))+(?:[^\s<>().,;:!?'"]|\((?:[^\s<>()]|\([^\s<>()]*\))*\)))/g;
  const dest = /\]\(((?:[^()\s]|\((?:[^()\s]|\([^()\s]*\))*\))+)\)/y;
  let out = "", last = 0, m;
  // Emphasis runs to the first closer after its opener. An opener without one takes the rest of the line along
  // unchanged, since the openers in it have none either, so no opener scans the line again.
  const em = (whole, before, text, closer) => (closer ? `${before}<em>${text}</em>` : whole);
  const fmt = (s, refs = true) => escHtml(s)
    .replace(/\*\*(.+?)\*\*/gs, "<strong>$1</strong>")
    .replace(/(^|[^\w*])\*(?!\s)(.+?)(\*(?!\w)|(?!.))/gs, em)
    .replace(/(^|[^\w])_(?!\s)(.+?)(_(?!\w)|(?!.))/gs, em)
    .replace(/~~(.+?)~~/gs, "<del>$1</del>")
    .replace(/\b([A-Za-z][A-Za-z0-9]*-\d+)\b/g, (whole, id) => (refs && get(id) ? `<a class="tref" href="#${escHtml(get(id).id)}" data-ref="${escHtml(get(id).id)}">${whole}</a>` : whole));
  const anchor = (href, html) => `<a href="${escHtml(href)}" target="_blank" rel="noopener noreferrer">${html}</a>`;
  // An anchor cannot hold another, so task IDs in link text stay plain. Without text, the URL names the link.
  const link = (href, text) => {
    const ok = /^(https?:|mailto:)/i.test(href), html = text ? fmt(text, !ok) : escHtml(href);
    return ok ? anchor(href, html) : html;
  };
  // A URL of several megabytes overflows the stack of the regex engine. It then stays text, and so may the links and
  // code after it on its line.
  const exec = (r) => { try { return r.exec(src); } catch (e) { return null; } };
  // A link's text runs to the first "]" after its "[", so all the brackets before one "]" share one look past it.
  let close = -1, target = null;
  while ((m = exec(re))) {
    const open = re.lastIndex - 1;
    if (m[2] && close < open) {
      close = src.indexOf("]", open);
      if (close < 0) close = src.length;
      dest.lastIndex = close;
      target = exec(dest);
    }
    if (m[2] && !target) { re.lastIndex = m.index + 1; continue; }
    out += fmt(src.slice(last, m.index));
    if (m[1] != null) out += `<code>${escHtml(m[1])}</code>`;
    else if (m[2]) {
      const text = src.slice(open + 1, close), img = m[2] === "![" ? imageSrc(target[1]) : null;
      out += img ? `<img src="${escHtml(img)}" alt="${escHtml(text)}" loading="lazy">` : link(target[1], text);
      re.lastIndex = close + target[0].length;
    }
    else out += anchor(m[3], escHtml(m[3]));
    last = re.lastIndex;
  }
  return out + fmt(src.slice(last));
}

function markdown(src, depth = 0) {
  // Only \n, \r\n and \r end lines. U+2028 and U+2029 belong to their line, like a no-break space, so every pattern
  // in this section that takes text with "." has the s flag, which lets "." match them.
  const lines = String(src).replace(/\r\n?/g, "\n").split("\n");
  let html = "", i = 0;
  // Quotes nest six deep at most, like lists, so that no description can nest deep enough to overflow the stack.
  // Deeper markers are text.
  const quoted = (l) => depth < 6 && /^>\s?/.test(l);
  const isBlockStart = (l) => quoted(l) || /^(```|#{1,6}\s|\s*([-*+]|\d+[.)])\s+|(-{3,}|\*{3,})\s*$)/.test(l);
  // A table starts with a row of cells over a row of dashes, one per cell, with colons for the alignment.
  const tableAt = (k) => {
    if (k + 1 >= lines.length || !lines[k + 1].includes("|")) return null;
    const head = tableCells(lines[k]), delims = tableCells(lines[k + 1]);
    return delims.length === head.length && delims.every((c) => /^:?-+:?$/.test(c)) ? { head, delims } : null;
  };
  while (i < lines.length) {
    const line = lines[i];
    let m, table;
    if (/^```/.test(line)) {
      const code = [];
      for (i++; i < lines.length && !/^```/.test(lines[i]); i++) code.push(lines[i]);
      i++;
      html += `<pre><code>${escHtml(code.join("\n"))}</code></pre>`;
    } else if ((m = /^(#{1,6})\s+(.*)$/s.exec(line))) {
      const lvl = Math.min(6, m[1].length + 2);
      html += `<h${lvl}>${inlineMd(m[2])}</h${lvl}>`;
      i++;
    } else if (/^(-{3,}|\*{3,})\s*$/.test(line)) {
      html += "<hr>";
      i++;
    } else if (quoted(line)) {
      const quote = [];
      for (; i < lines.length && quoted(lines[i]); i++) quote.push(lines[i].replace(/^>\s?/, ""));
      html += `<blockquote>${markdown(quote.join("\n"), depth + 1)}</blockquote>`;
    } else if (/^\s*([-*+]|\d+[.)])\s+/.test(line)) {
      const items = [];
      for (; i < lines.length; i++) {
        const lm = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/s.exec(lines[i]);
        if (lm) items.push({ indent: lm[1].replace(/\t/g, "    ").length, ordered: /\d/.test(lm[2]), text: lm[3], lists: [] });
        else if (/^\s{2,}\S/.test(lines[i]) && items.length) items[items.length - 1].text += " " + lines[i].trim();
        else break;
      }
      html += listHtml(items);
    } else if (!line.trim()) {
      i++;
    } else if ((table = tableAt(i))) {
      const align = table.delims.map((c) => (/^:-+:$/.test(c) ? "center" : /^:/.test(c) ? "left" : /:$/.test(c) ? "right" : null));
      const row = (cells, tag) => `<tr>${table.head.map((_, k) => `<${tag}${align[k] ? ` style="text-align: ${align[k]}"` : ""}>${inlineMd(cells[k] || "")}</${tag}>`).join("")}</tr>`;
      const body = [];
      for (i += 2; i < lines.length && lines[i].includes("|") && !isBlockStart(lines[i]); i++) body.push(row(tableCells(lines[i]), "td"));
      html += `<div class="table"><table><thead>${row(table.head, "th")}</thead>${body.length ? `<tbody>${body.join("")}</tbody>` : ""}</table></div>`;
    } else {
      const para = [];
      for (; i < lines.length && lines[i].trim() && !isBlockStart(lines[i]) && !tableAt(i); i++) para.push(inlineMd(lines[i]));
      if (!para.length) { para.push(inlineMd(lines[i])); i++; }
      html += `<p>${para.join("<br>")}</p>`;
    }
  }
  return html;
}

// Renders list items as lists. An item two or more columns deeper than the one above it starts a list inside
// that one, and a switch between bullets and numbers starts a new list. Lists nest six deep at most, so that
// no description can nest deep enough to overflow the stack.
function listHtml(items) {
  const stack = [{ indent: items[0].indent, lists: [] }], top = () => stack[stack.length - 1];
  for (const it of items) {
    while (stack.length > 1 && it.indent <= stack[stack.length - 2].indent + 1) stack.pop();
    const list = top().lists[top().lists.length - 1], prev = list && list.items[list.items.length - 1];
    if (prev && it.indent > top().indent + 1 && stack.length < 6) stack.push({ indent: it.indent, lists: prev.lists });
    const lists = top().lists, last = lists[lists.length - 1];
    if (last && last.ordered === it.ordered) last.items.push(it);
    else lists.push({ ordered: it.ordered, items: [it] });
  }
  const render = (lists) => lists.map(({ ordered, items }) => (ordered ? "<ol>" : "<ul>") + items.map((it) => {
    const cb = /^\[([ xX])\]\s+(.*)$/s.exec(it.text), sub = render(it.lists);
    return cb ? `<li class="task"><input type="checkbox" disabled${cb[1] !== " " ? " checked" : ""}> ${inlineMd(cb[2])}${sub}</li>` : `<li>${inlineMd(it.text)}${sub}</li>`;
  }).join("") + (ordered ? "</ol>" : "</ul>")).join("");
  return render(stack[0].lists);
}

// The cells of a table row, without its outer pipes; \| is a pipe inside a cell.
function tableCells(line) {
  const s = line.trim(), cells = [""];
  let edge = false;
  for (let k = 0; k < s.length; k++) {
    edge = s[k] === "|";
    if (s[k] === "\\" && s[k + 1] === "|") cells[cells.length - 1] += s[++k];
    else if (edge) cells.push("");
    else cells[cells.length - 1] += s[k];
  }
  if (s[0] === "|") cells.shift();
  if (edge && cells.length > 1) cells.pop();
  return cells.map((c) => c.trim());
}

// The task-list items that markdown() renders as checkboxes, in the same order: each one's text, whether
// it is checked, and where its mark (the character between the brackets) sits in `src`.
function taskItems(src) {
  const parts = String(src).split(/(\r\n?|\n)/), rows = [], items = [];
  for (let k = 0, at = 0; k < parts.length; k += 2) {
    rows.push({ line: parts[k], at });
    at += parts[k].length + (parts[k + 1] || "").length;
  }
  const scan = (rows, depth) => {
    for (let i = 0; i < rows.length;) {
      let m;
      if (/^```/.test(rows[i].line)) {
        for (i++; i < rows.length && !/^```/.test(rows[i].line); i++);
        i++;
      } else if (depth < 6 && /^>\s?/.test(rows[i].line)) {
        const quote = [];
        for (; i < rows.length && (m = /^>\s?/.exec(rows[i].line)); i++) quote.push({ line: rows[i].line.slice(m[0].length), at: rows[i].at + m[0].length });
        scan(quote, depth + 1);
      } else if (/^\s*([-*+]|\d+[.)])\s+/.test(rows[i].line)) {
        const list = [];
        for (; i < rows.length; i++) {
          const { line, at } = rows[i], lm = /^\s*([-*+]|\d+[.)])\s+(.*)$/s.exec(line);
          if (lm) list.push({ text: lm[2], at: at + line.length - lm[2].length });
          else if (/^\s{2,}\S/.test(line) && list.length) list[list.length - 1].text += " " + line.trim();
          else break;
        }
        for (const it of list) {
          const cb = /^\[([ xX])\]\s+(.*)$/s.exec(it.text);
          if (cb) items.push({ text: cb[2], checked: cb[1] !== " ", at: it.at + 1 });
        }
      } else i++;
    }
  };
  scan(rows, 0);
  return items;
}

// The board's images are kept next to it, in kanvas-files/ with names made from a hash of their bytes. The store
// says where the page finds one: the server serves them, a snapshot carries them, and a board opened from a file
// cannot reach them, so they stay text there.
const FILE_REF = /^kanvas-files\/[0-9a-f]{16}\.(png|jpg|gif|webp)$/;
function imageSrc(ref) {
  const s = typeof store === "undefined" ? null : store;
  return FILE_REF.test(ref) && s && s.imageUrl ? s.imageUrl(ref) : null;
}

// Checks or unchecks the `rank`-th item that reads `text` and keeps the rest of `src` as it is.
// Returns null when there is no such item any more.
function toggleTask(src, text, rank, checked) {
  const item = taskItems(src).filter((x) => x.text === text)[rank];
  if (!item) return null;
  return item.checked === checked ? src : src.slice(0, item.at) + (checked ? "x" : " ") + src.slice(item.at + 1);
}

