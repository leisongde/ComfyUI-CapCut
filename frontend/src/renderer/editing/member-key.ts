const MEMBER_KEY_STORAGE = "capcut.member.plus-key"

function storage(): Storage | null {
  try { return window.sessionStorage } catch { return null }
}

export function getMemberKey(): string {
  try { return storage()?.getItem(MEMBER_KEY_STORAGE)?.trim() || "" } catch { return "" }
}

export function setMemberKey(key: string): void {
  try {
    const target = storage()
    if (!target) return
    if (key.trim()) target.setItem(MEMBER_KEY_STORAGE, key.trim())
    else target.removeItem(MEMBER_KEY_STORAGE)
  } catch {}
}

export function clearMemberKey(): void { setMemberKey("") }
