"use client";

/**
 * Zero-dependency Markdown renderer tuned for the Morning Report produced by
 * src/chan_stocks/reporting/synthesizer.py. Renders safe React nodes only
 * (no dangerouslySetInnerHTML): headings (# .. ####), GFM pipe tables with a
 * shaded sticky header, unordered/ordered lists with nested sub-bullets,
 * horizontal rules, paragraphs, and inline **bold**, *italic* / _italic_,
 * and `code`. Image lines (local chart paths not reachable from the browser)
 * degrade to a muted caption instead of a broken <img>.
 */

import {
  createElement,
  Fragment,
  useMemo,
  type ReactNode,
} from "react";

/* ---------- inline formatting ---------- */

const INLINE_RE = /(\*\*[^*\n]+\*\*)|(`[^`\n]+`)|(\*[^*\n]+\*)|(_[^_\n]+_)/g;

function renderInline(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  let key = 0;
  INLINE_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = INLINE_RE.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith("**")) {
      nodes.push(<strong key={key++}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith("`")) {
      nodes.push(<code key={key++}>{token.slice(1, -1)}</code>);
    } else {
      nodes.push(<em key={key++}>{token.slice(1, -1)}</em>);
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

/* ---------- block-level parsing ---------- */

const HEADING_RE = /^(#{1,6})\s+(.*)$/;
const HR_RE = /^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/;
const LIST_RE = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const IMAGE_RE = /^\s*!\[([^\]]*)\]\([^)\s]*\)\s*$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

const HEADING_TAG = ["", "h1", "h2", "h3", "h4", "h5", "h6"] as const;

function splitRow(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|")) s = s.slice(0, -1);
  return s.split("|").map((c) => c.trim());
}

interface FlatItem {
  indent: number;
  ordered: boolean;
  text: string;
}

function collectListBlock(
  lines: string[],
  start: number,
): { flat: FlatItem[]; next: number } {
  const flat: FlatItem[] = [];
  let i = start;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim() === "") break;
    const m = LIST_RE.exec(line);
    if (m) {
      flat.push({
        indent: m[1].replace(/\t/g, "  ").length,
        ordered: /^\d/.test(m[2]),
        text: m[3],
      });
      i++;
      continue;
    }
    // Indented plain-text continuation line: append to the previous item.
    if (/^\s+\S/.test(line) && flat.length > 0) {
      flat[flat.length - 1].text += " " + line.trim();
      i++;
      continue;
    }
    break;
  }
  return { flat, next: i };
}

function buildList(
  flat: FlatItem[],
  pos: number,
  indent: number,
): { el: ReactNode; next: number } {
  const ordered = flat[pos].ordered;
  const slots: { text: string; child: ReactNode | null }[] = [];
  let i = pos;
  while (i < flat.length && flat[i].indent >= indent) {
    if (flat[i].indent > indent) {
      if (slots.length === 0) {
        i++;
        continue;
      }
      const sub = buildList(flat, i, flat[i].indent);
      slots[slots.length - 1].child = sub.el;
      i = sub.next;
      continue;
    }
    slots.push({ text: flat[i].text, child: null });
    i++;
  }
  const items = slots.map((s, idx) => (
    <li key={idx}>
      {renderInline(s.text)}
      {s.child}
    </li>
  ));
  return ordered
    ? { el: <ol>{items}</ol>, next: i }
    : { el: <ul>{items}</ul>, next: i };
}

function isBlockStart(line: string): boolean {
  return (
    HEADING_RE.test(line) ||
    HR_RE.test(line) ||
    IMAGE_RE.test(line) ||
    LIST_RE.test(line) ||
    line.trim().startsWith("|")
  );
}

function TableBlock({
  header,
  rows,
}: {
  header: string[];
  rows: string[][];
}) {
  return (
    <div className="md-report-table-wrap">
      <table className="md-report-table">
        <thead>
          <tr>
            {header.map((cell, ci) => (
              <th key={ci}>{renderInline(cell)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, ri) => (
            <tr key={ri}>
              {header.map((_, ci) => (
                <td key={ci}>{renderInline(row[ci] ?? "")}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function parseBlocks(lines: string[]): ReactNode[] {
  const out: ReactNode[] = [];
  let i = 0;
  let key = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim() === "") {
      i++;
      continue;
    }

    // GFM pipe table: header row followed by a | --- | separator row.
    if (
      line.trim().startsWith("|") &&
      i + 1 < lines.length &&
      TABLE_SEP_RE.test(lines[i + 1])
    ) {
      const header = splitRow(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(splitRow(lines[i]));
        i++;
      }
      out.push(<TableBlock key={key++} header={header} rows={rows} />);
      continue;
    }

    const heading = HEADING_RE.exec(line);
    if (heading) {
      const level = Math.min(heading[1].length, 6);
      out.push(
        createElement(
          HEADING_TAG[level],
          { key: key++ },
          renderInline(heading[2]),
        ),
      );
      i++;
      continue;
    }

    if (HR_RE.test(line)) {
      out.push(<hr key={key++} />);
      i++;
      continue;
    }

    const image = IMAGE_RE.exec(line);
    if (image) {
      // Local chart paths are not reachable from the browser; show a caption.
      out.push(
        <p key={key++} className="md-report-img">
          {image[1] || "chart"}
        </p>,
      );
      i++;
      continue;
    }

    if (LIST_RE.test(line)) {
      const { flat, next } = collectListBlock(lines, i);
      const { el } = buildList(flat, 0, flat[0].indent);
      out.push(<Fragment key={key++}>{el}</Fragment>);
      i = next;
      continue;
    }

    // Paragraph: consecutive plain lines until a blank line or new block.
    const para: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !isBlockStart(lines[i])
    ) {
      para.push(lines[i].trim());
      i++;
    }
    if (para.length > 0) {
      out.push(<p key={key++}>{renderInline(para.join(" "))}</p>);
    }
  }
  return out;
}

export default function MarkdownView({ markdown }: { markdown: string }) {
  const blocks = useMemo(
    () => parseBlocks(markdown.split(/\r?\n/)),
    [markdown],
  );
  return <div className="md-report">{blocks}</div>;
}