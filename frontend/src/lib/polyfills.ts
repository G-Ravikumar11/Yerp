// Chrome 109 - the last on Windows 7, 8 and Server 2012, where the biometric office machines are - lacks a few newer
// pieces the libraries use. Each is filled in only where it is missing.

if (typeof (Promise as unknown as { withResolvers?: unknown }).withResolvers !== 'function') {
  // Used by the PDF viewer (pdf.js); Chrome 119 and later have it.
  Object.defineProperty(Promise, 'withResolvers', {
    configurable: true,
    writable: true,
    value: function withResolvers<T>() {
      let resolve!: (value: T | PromiseLike<T>) => void
      let reject!: (reason?: unknown) => void
      const promise = new Promise<T>((res, rej) => {
        resolve = res
        reject = rej
      })
      return { promise, resolve, reject }
    },
  })
}

export {}
