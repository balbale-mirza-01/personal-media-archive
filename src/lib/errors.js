// Thrown by every store write while the app shows the read-only offline copy.
export class OfflineReadOnlyError extends Error {
  constructor(message = "Read-only while offline.") {
    super(message);
    this.name = "OfflineReadOnlyError";
  }
}
