import { useStore } from "./StoreContext";

export const READ_ONLY_TIP = "Read-only while offline";

// Spread `ro` onto any control that writes data:
//   const { ro } = useReadOnly();  <button {...ro} ...>
// Offline the control is disabled and shows a tooltip.
export function useReadOnly() {
  const { readOnly } = useStore();
  const ro = readOnly
    ? { disabled: true, title: READ_ONLY_TIP, "data-readonly-ctl": "" }
    : {};
  return { readOnly, ro };
}
