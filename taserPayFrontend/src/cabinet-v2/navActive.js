export const isCabinetNavLinkActive = (link, router) => {
  const currentRoute = router.currentRoute.value

  if (!link.to)
    return false

  if (link.activeMatch?.name) {
    if (currentRoute.name !== link.activeMatch.name)
      return false

    if (link.activeMatch.tab)
      return (currentRoute.query.tab ?? 'main_info') === link.activeMatch.tab

    return true
  }

  const target = typeof link.to === 'string' ? { name: link.to } : link.to
  const targetName = target.name

  if (!targetName || currentRoute.name !== targetName)
    return false

  if (targetName === 'user') {
    const targetTab = target.query?.tab ?? 'main_info'

    return (currentRoute.query.tab ?? 'main_info') === targetTab
  }

  if (target.params) {
    return Object.entries(target.params).every(([key, value]) => String(currentRoute.params[key]) === String(value))
  }

  return true
}
