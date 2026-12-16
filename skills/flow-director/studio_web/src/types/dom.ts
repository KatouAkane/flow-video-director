/** The server renders the board. These helpers bind that fixed DOM, not user markup. */
export function find<E extends Element = HTMLElement>(scope: ParentNode, selector: string): E | null {
  return scope.querySelector<E>(selector);
}

export function must<E extends Element = HTMLElement>(scope: ParentNode, selector: string): E {
  const element = find<E>(scope, selector);
  if (!element) throw new Error("Missing board element: " + selector);
  return element;
}

export function all<E extends Element = HTMLElement>(scope: ParentNode, selector: string): E[] {
  return Array.from(scope.querySelectorAll<E>(selector));
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
