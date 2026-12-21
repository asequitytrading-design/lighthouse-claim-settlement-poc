// The product's name and mark as people see them. Internal names (commands, settings, tables) stay "lighthouse".
export const PRODUCT = "Nebula";

const SWOOSH =
  "M75.8 18.1L78.8 19.8L81.4 21.8L83.6 23.9L85.3 26.2L86.7 28.6L87.5 31.1L88.1 33.7L88.2 36.4L88.0 39.1L87.4 42.0L86.5 44.9L85.2 47.9L83.6 50.9L81.7 53.9L79.4 56.8L76.9 59.8L74.0 62.6L71.0 65.3L67.6 67.8L64.2 70.1L60.5 72.3L56.8 74.2L53.0 75.8L49.2 77.2L45.4 78.2L41.7 79.0L38.1 79.5L34.7 79.7L31.5 79.7L28.5 79.4L25.8 78.8L23.3 78.1L21.1 77.2L19.2 76.0L17.5 74.7L15.9 73.2L14.6 71.4L13.6 69.4L12.7 67.0L12.2 64.4L12.0 61.4L12.2 58.2L12.8 54.8L13.8 51.3L15.2 47.6L17.0 43.9L19.2 40.1L21.7 36.4L21.7 36.4L18.1 39.2L14.9 42.3L12.0 45.6L9.4 49.1L7.3 52.7L5.5 56.4L4.3 60.3L3.5 64.1L3.2 68.1L3.5 72.0L4.4 75.8L5.9 79.5L8.1 82.9L10.8 85.9L13.9 88.6L17.5 90.7L21.5 92.4L25.7 93.7L30.2 94.4L34.8 94.6L39.5 94.4L44.3 93.8L49.1 92.7L53.9 91.2L58.7 89.4L63.3 87.2L67.8 84.6L72.0 81.7L76.1 78.6L79.9 75.2L83.3 71.6L86.5 67.7L89.2 63.8L91.5 59.7L93.4 55.6L94.9 51.4L95.8 47.2L96.3 43.2L96.2 39.2L95.6 35.4L94.5 31.9L92.9 28.7L90.8 25.8L88.4 23.4L85.6 21.4L82.6 19.9L79.3 18.8L75.8 18.1Z";
const STAR = "M50 27Q52.7 47.2 73 50Q52.7 52.7 50 73Q47.2 52.7 27 50Q47.2 47.2 50 27Z";
const SPARK = "M86 5.5Q86.7 11.2 92.5 12Q86.7 12.7 86 18.5Q85.2 12.7 79.5 12Q85.2 11.2 86 5.5Z";

/** A star in a sweep of light. From 24 px; the browser tab has the bolder nebula.svg. */
export function Mark({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <svg viewBox="0 0 100 100" aria-hidden="true" className={className}>
      <path d={SWOOSH} fill="rgb(var(--rule))" />
      <path d={STAR} fill="rgb(var(--accent))" />
      <path d={SPARK} fill="rgb(var(--control))" />
      <circle cx="25" cy="73" r="3.2" fill="rgb(var(--control))" />
    </svg>
  );
}
