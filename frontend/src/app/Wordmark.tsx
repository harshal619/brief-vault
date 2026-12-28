export function Wordmark({ compact = false }: { compact?: boolean }) {
  return (
    <span className="wordmark">
      <span className="wordmark__glyph" aria-hidden="true">
        <svg
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="#fff"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M4 5h11a3 3 0 0 1 3 3v11" />
          <path d="M4 5v14h11" />
        </svg>
      </span>
      {!compact && <span className="wordmark__text">Brief Vault</span>}
    </span>
  );
}
