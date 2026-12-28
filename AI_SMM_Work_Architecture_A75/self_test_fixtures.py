"""Sample files for the self-test and the tests: Word 97 and Excel 97 made in LibreOffice (zlib + base64).

They are in a module because the release tree allows no binary files next to the tests.
"""
import base64
import zlib

BRIEF_DOC = (
    'eNrtWl1sXMUVPnN3vN51EnvtGCfELrkJGyeYsFkvjuO/GHttgnES24kpoeWnsrNr7GB7t7ZDE8SDlQpUqaqUAhIvSKgV8ACo'
    'ys9jH4CXPCAhWios0afwCEJqiOgDqvD2O+fO3Vz/BO9uLErKHuvszJw752fOnDkzc6//9nHl1T9d3PY5LYN28tFiJkh+D00B'
    'q9xGiMgytMVMJuOSM0W4reA7U/IcasxfCZDnvBQYMHNbhnIDcCNwE7AcWOGEAFWaPptNWYTbC45TCn9zZNODNI1yhs5SPlCD'
    'iPHKy4VnMcd+uUJRf+H63fx9s/UfBK61/nlP4PVfDbxDYoJoC3Ar8E7gNmAtsA74M+BdwO1AG7gDuBN4NzAM3AWsB+4G7jG2'
    'NaC819TvK+aZdQUFb/rKnBjyBy2Jifed0DjE83d04uRMajY1NmefSM0k7utNPXN6Kjk9JzFxdJhpvamTEglcj6AhzyMt9E3r'
    'pV+vHYvKOUYUDFWIpjJIeVwi0oFfIjS/zlhcIpYHkN9maIpGaNLEcWOYGsKqG+G2j+INNNjvo2PAnv6tNNUX1LPAoX5N0306'
    'MAd8qr+ERvDsV32tmjpIhT5Ql1SHrI0+SkJugiaQO59GPDcSD0dhBQz2+yHUD6FR2h9QI/176YmAuvk4mmhx+/XM1yh5TJyL'
    'E0DOzEnI7aFx6JkBnhTKDM0KV7NwKdUsK/CQyeVr80Xo56HrmUoVMaM4S2l5OikjeUbWerwhmB4nmqfOBnUOehRdQskrv088'
    'OkHPoeQ9gz1r0xHhTaLHAEaw+Q3kgzdqVTjB+gauBNyB7hLC4A1CfcLnq6ChK4H5+Xny+bD0pcexGz00vLgRY90VUhSTsVaI'
    'h56FtknYkJaxHsfvHJ2GZdMyC5txgm2Gy6Ow/aKKq6hkrkdg7Si4HO849ifld1a4qsU7NjQdF+/4s15l/3DOu4M2wTTrk6o3'
    'dylrY1hx/+3oP2r6uzHh9q9Z0b9XvDmjeiV/evvbqPHM2yu0bnGk/KPqLVdKvUg5p+olaz8sfEk6I62txF00PdVfSl20E9a9'
    'pLokq/dAQxpyJ2TsnM/vxFydwVydEZ4qWQbwG7Ny1D8ZUDbtC11Uf1a2zAXP8ywksLe2GR0Rioc4Ppx4ikN2AjFlw9ts0Zzs'
    'IbXZmCDqNPHUKTYtXUVsUx36XpO+ftgUwmoKYDUFYFsdjKoT/m71ifBvWjKny2VtwI7jC6uRsOLR+XktmnV4WUYjqUuyH293'
    'iaCzA3L9K+BY8MZu6PIwWCEPYcjZKWWrfKjmvMolbT0CA6dg6ixMHkD5GwnglKQpnpb9kJNLXhyGm6cw+JQkt/vrc9PeLcvX'
    'SYgTbHHl2jw87aMSjiPZ8LGhPymyxnIY02F/btadkAV5DEuZ+X4BqTZSeVL08fROoE9rjrIOwbok/oZFFi/x9hw5B2T5pWSM'
    'Lm9ruFCtwzwzocK97Mrxzlwc4asCf8AuPY04HlerbK3m4PW2tEol4H97vnQF1Q3v3T45k8m6KMItHEqi6y9zWTawc5ykvC2Z'
    'z6/7YoaDyFrtXEdXX3j9+reD46F3/hige3df/oxted7cL/h5i0maXeaOccSczx4zd42EuW+kzfC/+M65O1hmXF0efbnU87Gf'
    'KdanH336WqQ29PKrsH/vt3/h/bpkGe0Jc89RBkMeW29G/zHBV28qddQOIpauVb3nDRmz+5VTz0hqcmS6ZZVACuoaOuhJapfX'
    'vKdWyO6qTN1vfML15fA753xrYrw5h1jnPtV5jBwnfImyR5fx/R7ttHXrnj1VYBL9D9wy6tH/rHZu1UX4/4RTJg5/aLDos6Lz'
    'i1CEnzRU6i7donu1TVH9gI7r/boNbZveoS26SXfiaaeO6SOg29SlB4XWof+Kc1k9aO140oazKFO7wR1F3zb82tQukqLgZ3oM'
    'lANCfwi/3SgfAAdLjOpW1A7qHh2BnJ1St6nadvo3oh2HlhZIOIyeNrFt3Zq524Ct6M30COyxIaNRRsN6S2m3aIqLBG6X0g4Z'
    'y360D0NKr1jXgd9DoMVMrxg5VjnWst0H8bRJxjogUvrkrRO/d9prvpo8Le/NZmkc7UnzFgy8OEjFqJkicob90YJ561GEnyQo'
    'nv824IfAfwK/NG++/u3t9S9v46q38Xdv42Beql8hqgmrLWH18BhfCAILUb4MjAbsCr6CWr4KQWVKl6Y8tOCCHLGrFvj4njGY'
    'raXzIjct+EkpX51TsdyKdisBVMaayNdE+xY2oCe/rLZ85LSsJS3NLeW2Ap5nylJLWpanp7L0klaWj8qr2VGOl3xhGglnX6Ty'
    'J4zvfeqvNTTUy1T2+bUsdwnPdQjrPwqMBZ073zXvNC35z5DHvY1jP0yIltWuHNeL3xs75IkfN3Yk2D20/2HsrBIt1urRskp8'
    'WOsaH6TbqSNKXUNE8SGLtl84F7EvXOnecWFa77xwwLr7/AErDIzheeP5x6xomn15P1p7YlQeLabP2x/W8/8/OMSWf0NejYeD'
    'dn6DuwH1yCeCNA3SKJ3K/1UrFj5r1GS+4uR6685ugIPy5ajg7ATtrNeXh362133j1Oj5elUIlBv9+fz/B9v6pDnzldAwnYb/'
    'p+Q78Vn5jjiW/WJ+4zvhzWAP9Lv/M5Kr/nuA75r6CdGVoF6UJ8US52tsrrCtgPHz0N33liUrNOfnj5YC9O8Fzq3jGr6V///5'
    'L1jHfro='
)

REPORT_XLS = (
    'eNrtV19oW2UUP9/Nl/Qm7drbrvXP/nTXumXdmkq7Kcbp1rRdNwebKbHilIGm2W2tS5uSZehAMeucIDhQ9rCXgQz6Iop/EBRx'
    'YosvPiiKMJjiQ+fb0IdMFBmsuZ5z7nfbGBtM4hj+ybmc78/vO9//c84939dfNS+cf2/NZSii+8EDedsPvgJMIOtuxQDQFJa3'
    'bduF7Rr9q2hR5XSHEu/Pi0x3Xqfu1a/yGv03KQYp/DJgwhBMYZ6G41AJ3YIaUzheOX3yZcqVS7X5q5+f/Df5cQ9ysf2Tryf7'
    'DyDXIzcgr0JuRG5yfgHQjNyCvBq5FbmNdQLgVuTbkG9HXoO8Fnkd8no1/waVE3dg+U5V31TzNzeV/Dreos8LH6/6gq6c7/4y'
    'asS7cp714gfkQzBNujEYTybMm0UDvIa4oDXMoZLuxJKAc4g2wjuMXuB0J2sfUgTMsNLog1qE136a0w5OG4H6f8h9vmOkF/Xy'
    'c7KeF15VRuAV/ej/JiAOyeJWuHGt7bIBZsm+9lpTVjqeXGC7mYVfbbPARudMwqk747+Uh2sV4vC/w2fx7FY65y5HPleMbymB'
    'h0rgW0vg/j/hZzS0qSzYlBtZD+fNWR/nLVnJ+epsHeetWa/9JOvuKdTkC9Kx1LQ1nUpnXkHbFPjNCx0ZYOS0gB/hcfLQuRjP'
    '5cuRJyYTdiP2Qt4O9TmyoU/R3+twQqDH1+dEBNMItF81HJ+vo+/X0afrv6Hbvw6P8X/CYbFO3iP7ZVTukVhpl0Nym+yRAzIA'
    'YoPcJe+WfTKM7Xsx3YFcRzI7sD0qe2VE7pc+EOtRzq3a+LvRISKd301Cb0Nevq42lWv0T3J8l/EH39WAezyMeydrb+b9Gjjc'
    '9TeufnNgdLjvCcazy68Y2KTxYYoT2DIvt3KPLk5nWLYVNsIdAMHBYMfIxKR11HzIesaMpSbjU6GYNX4sGU93BHu3BfvbUFOC'
    'fyk3HB+3zODwSZ7gRU6DuJjtTFf6NheUO7F8svvSTPelXN+WgvJ5dGh+3KLgbwZCIiTcPm4u4BEcW4fn+QwBXtKbOKc69frI'
    't1zX8Dtbv1zHQEC8rOqgNXLmWUp1zXDLjmsTTYyJFTCtCFvkQMIJHUDVBNbEUk3ji3NqgiVpzk/QxQuWjH1GWMxLkiSjsYxU'
    'Mpoj8z1hPh/J/ATDNGLuQUcNcrpSeeqCY+d6nP65Tsb9OWOFYEmDAPejPqTwu7QW+MDn/HEAHsCbAA5rmtQpqf0CjKO9jOuF'
    'Awk3QAsUvqnztifgxHCGrjm+wWnaQzHTgYlEOnU0NZYxh55NWEnzvnu7R+KjVjJpsboPTIyNhf9O7Cgcp1A15W0aQ1tpXFg4'
    '9frP16JPGW++pkPX5ve/peN+TtkptYdVfBlRR7JfxZkHVax5WMWb0ypGvbII0K7KPaqfS+WUK1k/IdrFLy+eu2utceYsrj90'
    '7e3d5O+KsEMqznW9qVGw1lL4P4lu5PuP91mkwyv1IUPJ+p3yozh7Go7AKK/jSMXrb2EH5rxd7AreVcfrXD0dxHknUceiuIan'
    'q5rfU/AGK6cP6fC+JTuJYkxoVX1/5AQrff+Z6q3GkSk8DMdw/5MYm9Ld70MtGOM7ISSDMWsKkdLUqeb3VnD++D+Ft5bm340z'
    'JHgNFmtgZesJV7H/jciZ2vuf6Xc7YymD'
)


def sample(blob) -> bytes:
    return zlib.decompress(base64.b64decode(''.join(blob)))
