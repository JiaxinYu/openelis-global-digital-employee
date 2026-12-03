import React from "react";

/**
 * XSS-Safe Markdown renderer (NFR-003).
 *
 * Strictly NEVER uses dangerouslySetInnerHTML or innerHTML.
 * Parses headings, lists, code blocks, inline bold/italic/code, and safe links
 * exclusively into escaped React elements.
 */

const SAFE_URL_RE = /^(https?:\/\/|\/)/i;

function renderInline(text, keyPrefix) {
  if (!text) return null;
  const tokens = [];
  // Matches: [label](url) | **bold** | `code` | *italic*
  const pattern =
    /(\[([^\]]+)\]\(([^)\s]+)\)|\*\*([^*]+)\*\*|`([^`]+)`|\*([^*]+)\*)/g;
  let lastIndex = 0;
  let match;
  let idx = 0;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      tokens.push(text.slice(lastIndex, match.index));
    }

    if (match[2] && match[3]) {
      const label = match[2];
      const href = match[3];
      if (SAFE_URL_RE.test(href)) {
        const isExternal = /^https?:\/\//i.test(href);
        tokens.push(
          <a
            key={`${keyPrefix}-a-${idx++}`}
            href={href}
            className="de-md-link"
            target={isExternal ? "_blank" : undefined}
            rel={isExternal ? "noopener noreferrer" : undefined}
          >
            {label}
          </a>,
        );
      } else {
        // Unsafe URI scheme (e.g. javascript:, data:) rendered strictly as plain text
        tokens.push(`${label} (${href})`);
      }
    } else if (match[4]) {
      tokens.push(<strong key={`${keyPrefix}-b-${idx++}`}>{match[4]}</strong>);
    } else if (match[5]) {
      tokens.push(
        <code key={`${keyPrefix}-c-${idx++}`} className="de-md-inline-code">
          {match[5]}
        </code>,
      );
    } else if (match[6]) {
      tokens.push(<em key={`${keyPrefix}-i-${idx++}`}>{match[6]}</em>);
    }

    lastIndex = pattern.lastIndex;
  }

  if (lastIndex < text.length) {
    tokens.push(text.slice(lastIndex));
  }

  return tokens;
}

export default function SafeMarkdown({ content }) {
  if (!content) return null;
  const lines = String(content).replace(/\r\n/g, "\n").split("\n");
  const elements = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block
    if (line.trim().startsWith("```")) {
      const codeLines = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      i += 1; // skip closing fence
      elements.push(
        <pre key={`pre-${i}`} className="de-md-code-block">
          <code>{codeLines.join("\n")}</code>
        </pre>,
      );
      continue;
    }

    // Blank line
    if (!line.trim()) {
      i += 1;
      continue;
    }

    // Headings
    const headingMatch = /^(#{1,3})\s+(.+)$/.exec(line);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const body = renderInline(headingMatch[2], `h-${i}`);
      if (level === 1) {
        elements.push(
          <h4 key={`h-${i}`} className="de-md-h1">
            {body}
          </h4>,
        );
      } else if (level === 2) {
        elements.push(
          <h5 key={`h-${i}`} className="de-md-h2">
            {body}
          </h5>,
        );
      } else {
        elements.push(
          <h6 key={`h-${i}`} className="de-md-h3">
            {body}
          </h6>,
        );
      }
      i += 1;
      continue;
    }

    // Unordered list
    if (/^\s*[-*]\s+/.test(line)) {
      const listItems = [];
      const startIdx = i;
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        const text = lines[i].replace(/^\s*[-*]\s+/, "");
        listItems.push(
          <li key={`ul-li-${i}`}>{renderInline(text, `ul-${i}`)}</li>,
        );
        i += 1;
      }
      elements.push(
        <ul key={`ul-${startIdx}`} className="de-md-list">
          {listItems}
        </ul>,
      );
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const listItems = [];
      const startIdx = i;
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        const text = lines[i].replace(/^\s*\d+\.\s+/, "");
        listItems.push(
          <li key={`ol-li-${i}`}>{renderInline(text, `ol-${i}`)}</li>,
        );
        i += 1;
      }
      elements.push(
        <ol key={`ol-${startIdx}`} className="de-md-list de-md-ordered">
          {listItems}
        </ol>,
      );
      continue;
    }

    // Regular paragraph
    elements.push(
      <p key={`p-${i}`} className="de-md-paragraph">
        {renderInline(line, `p-${i}`)}
      </p>,
    );
    i += 1;
  }

  return <div className="de-safe-markdown">{elements}</div>;
}
