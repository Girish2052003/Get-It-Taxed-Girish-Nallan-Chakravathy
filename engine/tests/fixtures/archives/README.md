# Public RAR decoder acceptance fixture

`rar5-crc.rar`, `rar5-crc.expected.txt`, and `RARFILE-LICENSE.txt` are copied
unchanged from Marko Kreen's public `rarfile` project, tag `v4.5`, commit
`60c8513276ea462c39822db487c10111b9039442`:

- [Original archive](https://github.com/markokr/rarfile/blob/60c8513276ea462c39822db487c10111b9039442/test/files/rar5-crc.rar)
- [Original header expectation](https://github.com/markokr/rarfile/blob/60c8513276ea462c39822db487c10111b9039442/test/files/rar5-crc.rar.exp)
- [ISC licence](https://github.com/markokr/rarfile/blob/60c8513276ea462c39822db487c10111b9039442/LICENSE)

The archive contains public test data only: `stest1.txt` (RAR5 compression
method 3, 55 compressed bytes) and `stest2.txt` (stored, 2,048 bytes). Each
decoded member is the same 2,048-byte sequence of three-digit numbers and line
breaks. These are decoder tests, not financial examples or customer evidence.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `rar5-crc.rar` | 2,285 | `9e42359428fe8d6c364536a3fe2ff4b705b4af63dfe0f56bd5cac8d042abd803` |
| `rar5-crc.expected.txt` | 766 | `d436eaad6f54c019d1cf4030ff80b332a2d260a0910b1f64377f3bcec3e5b911` |
| `RARFILE-LICENSE.txt` | 756 | `351350167805c294c7b3e170081ce1265445c46fbeb3e999e13b616c90c64a20` |
| Each decoded member | 2,048 | `2eaebb4c18cdef7f20089f8a2fa3475bc59c2a193f66e2f1513609a4bef13e22` |

The native builder checks the committed archive digest and both decoded member
digests offline. The fixture and its full ISC notice are retained in the test
tree; application payloads contain the built decoder and UnRAR's full licence
and acknowledgement notices.
