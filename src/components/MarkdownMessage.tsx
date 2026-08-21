"use client";

import type { ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

type MarkdownMessageProps = {
  children: string;
};

const KEYWORDS = new Set([
  "as",
  "async",
  "await",
  "break",
  "case",
  "catch",
  "class",
  "const",
  "continue",
  "def",
  "default",
  "delete",
  "do",
  "else",
  "export",
  "extends",
  "finally",
  "for",
  "from",
  "function",
  "if",
  "import",
  "in",
  "interface",
  "let",
  "new",
  "of",
  "private",
  "protected",
  "public",
  "return",
  "static",
  "switch",
  "throw",
  "try",
  "typeof",
  "var",
  "while",
  "with",
  "yield",
]);

const TYPES = new Set([
  "any",
  "boolean",
  "dict",
  "float",
  "int",
  "list",
  "number",
  "object",
  "Set",
  "String",
  "string",
  "tuple",
  "undefined",
  "unknown",
  "void",
]);

const CODE_TOKEN_PATTERN = /\/\*[\s\S]*?\*\/|\/\/[^\r\n]*|#[^\r\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b(?:0x[\da-fA-F]+|\d+(?:\.\d+)?)\b|[A-Za-z_$][\w$]*|[{}()[\];,.=:<>+*/!?&|%-]/g;

function highlightCode(source: string): ReactNode[] {
  const output: ReactNode[] = [];
  let cursor = 0;
  let match: RegExpExecArray | null;

  while ((match = CODE_TOKEN_PATTERN.exec(source)) !== null) {
    const value = match[0];
    const start = match.index;
    if (start > cursor) output.push(source.slice(cursor, start));

    let tokenKind: "comment" | "string" | "number" | "keyword" | "type" | "function" | "operator" | null = null;
    if (value.startsWith("//") || value.startsWith("/*") || value.startsWith("#")) tokenKind = "comment";
    else if (/^["'`]/.test(value)) tokenKind = "string";
    else if (/^(?:0x[\da-fA-F]+|\d)/.test(value)) tokenKind = "number";
    else if (KEYWORDS.has(value)) tokenKind = "keyword";
    else if (TYPES.has(value) || /^[A-Z][A-Za-z\d_$]*$/.test(value)) tokenKind = "type";
    else if (/^[{}()[\];,.=:<>+*/!?&|%-]$/.test(value)) tokenKind = "operator";
    else if (/^\s*\(/.test(source.slice(start + value.length))) tokenKind = "function";

    output.push(
      tokenKind ? (
        <span key={`${start}-${tokenKind}`} className={`chat-code-token chat-code-token--${tokenKind}`}>
          {value}
        </span>
      ) : (
        value
      ),
    );
    cursor = start + value.length;
  }

  if (cursor < source.length) output.push(source.slice(cursor));
  return output;
}

/**
 * Render model output as Markdown without allowing arbitrary HTML into the chat
 * surface. The renderer is intentionally small; the visual treatment lives in
 * globals.css so it stays consistent with both light and dark themes.
 */
export function MarkdownMessage({ children }: MarkdownMessageProps) {
  return (
    <div className="chat-markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ children: linkChildren, href }) => (
            <a href={href} target="_blank" rel="noreferrer">
              {linkChildren}
            </a>
          ),
          code: ({ children, className }) => {
            const source = String(children).replace(/\n$/, "");
            const language = /language-([\w-]+)/.exec(className || "")?.[1];
            const block = Boolean(language) || String(children).includes("\n");

            if (!block) return <code>{children}</code>;

            return (
              <code className="chat-code-block__code" data-language={language}>
                {highlightCode(source)}
              </code>
            );
          },
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
