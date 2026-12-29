import { ExternalLink } from "lucide-react";
import { Link } from "react-router-dom";

// A title's page in a new tab, so the list behind it keeps its results.
export function TitleLink({ id, title }) {
  return (
    <Link
      to={`/media/${id}`}
      target="_blank"
      rel="noopener noreferrer"
      title="Opens in a new tab"
      className="inline-flex items-center gap-1 text-teal-600 dark:text-teal-400 hover:underline"
    >
      {title}
      <ExternalLink className="h-3 w-3 shrink-0" />
    </Link>
  );
}
