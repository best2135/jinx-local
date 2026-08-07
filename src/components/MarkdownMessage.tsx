"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

type MarkdownMessageProps = {
  children: string;
};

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
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
