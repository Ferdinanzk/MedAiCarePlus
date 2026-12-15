/** What the page's libraries call and Chrome 88 (the dashboard on Kebbi) does not have yet. Imported first. */
if (!Object.hasOwn) {
  Object.hasOwn = (object: object, key: PropertyKey) => Object.prototype.hasOwnProperty.call(object, key)
}
