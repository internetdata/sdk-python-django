# Changelog

What each release changed for you, newest first. Each line is a commit's summary, linked to its full description and diff.

## 2.0.18 - 2027-01-01

### Fixes

- Require internetdata 3.8.3 to reject ambiguous base URLs at startup ([`f58bf36`](https://github.com/internetdata/sdk-python-django/commit/f58bf36d0a67c4c2956c5c4fe68a63e7dc8e4162))

## 2.0.17 - 2026-12-30

### Fixes

- Require internetdata 3.8.2: a negative depth or an @ past a base_url's host is refused ([`44affc7`](https://github.com/internetdata/sdk-python-django/commit/44affc7331706bb3b51a26fada079d1dc8ea836c))

## 2.0.16 - 2026-12-29

### Fixes

- An async view that calls a block_if view with an async on_blocked no longer answers 500 ([`cc4c554`](https://github.com/internetdata/sdk-python-django/commit/cc4c55478cdf7f3d14c2caa8015d17a5b6d3b5be))
- Require internetdata 3.8.1: an address with its port is checked, not let through ([`f5f236f`](https://github.com/internetdata/sdk-python-django/commit/f5f236f532a5bc05bfef4d8954b8fb82bf2eb4f9))

## 2.0.15 - 2026-12-28

### Features

- Require internetdata 3.8.0: an async skip or ip_selector no longer lets visitors in ([`9f25549`](https://github.com/internetdata/sdk-python-django/commit/9f25549b0a6fc034e56f18ea1908d47d5854b4d2))

## 2.0.14 - 2026-12-27

### Fixes

- An async def on_blocked answers a refused visitor ([`f2c66bd`](https://github.com/internetdata/sdk-python-django/commit/f2c66bd97ec2fd89fa827031d5e3f74a66f9b098))
- Require internetdata 3.7.1: the key is no longer printed, and a bad base_url stops the app at startup ([`5295d9e`](https://github.com/internetdata/sdk-python-django/commit/5295d9e3f2e2e894893f5366d3dd692c370d862f))

## 2.0.13 - 2026-12-26

### Features

- Require internetdata 3.7.0: a wrong base URL is logged, and a base_url password is never printed ([`6503cc8`](https://github.com/internetdata/sdk-python-django/commit/6503cc8658d26e2f5cd085702ce90fd2ddb8ac9f))

### Fixes

- block_if through method_decorator on an async view's dispatch refuses with a 403 ([`5f86b3f`](https://github.com/internetdata/sdk-python-django/commit/5f86b3f557c714a90df0d135a18ac02563ee7080))

## 2.0.12 - 2026-12-24

### Fixes

- A refused visitor stays refused when on_blocked returns nothing ([`072cfee`](https://github.com/internetdata/sdk-python-django/commit/072cfee8e1527de47d2de63b2d8f9ab6ab9c57f4))
- An on_blocked that cannot be called is refused where it is set ([`0f76246`](https://github.com/internetdata/sdk-python-django/commit/0f76246d2e11faca6ac091ef0abbf318b7342e1c))

## 2.0.11 - 2026-12-24

### Features

- Require internetdata 3.6.0: a refused key and a failed lookup are logged, and a long User-Agent no longer gets past a block ([`754c5b3`](https://github.com/internetdata/sdk-python-django/commit/754c5b3e15aea186bd3f45610dd47173bec80b78))

### Fixes

- An on_blocked of None leaves the middleware's own refusal ([`6cd1e66`](https://github.com/internetdata/sdk-python-django/commit/6cd1e66ca8170253b99e021ba430398a1d9bda30))
- block_if through method_decorator warns once, not on every request ([`7aa415e`](https://github.com/internetdata/sdk-python-django/commit/7aa415eee6273ec73f2e7b4ced87e994f3b934d8))

## 2.0.10 - 2026-12-23

### Fixes

- Require internetdata 3.5.1: the middleware warns once of a non-public client address, whatever the address ([`9ac3144`](https://github.com/internetdata/sdk-python-django/commit/9ac3144546e8f890072220a6a1ec278223681046))
- README: a server using no key has a quota of its own ([`a06847d`](https://github.com/internetdata/sdk-python-django/commit/a06847dfff799956efc838e7cb6eaf1f60234eb0))

## 2.0.9 - 2026-12-16

### Features

- Require internetdata 3.5.0: IP Place's is_place and place, and the capped answer's new message ([`b247311`](https://github.com/internetdata/sdk-python-django/commit/b247311a637cd2fb8e6bea9dcc8e80c9d1dbe75a))

## 2.0.8 - 2026-12-13

### Fixes

- Require internetdata 3.4.3: an optional member sent as null reads as absent, and a skip or selector that cannot be called is refused where the middleware is built ([`78dbe52`](https://github.com/internetdata/sdk-python-django/commit/78dbe521b20d93803448952f8de5aca604600584))

## 2.0.7 - 2026-12-12

### Fixes

- Require internetdata 3.4.2: a cache size or TTL no cache can keep is refused where the client is built ([`6720d68`](https://github.com/internetdata/sdk-python-django/commit/6720d68a67ac5fa11cd5b84bed43224b03216ed9))

## 2.0.6 - 2026-12-12

### Fixes

- Require internetdata 3.4.1: the middleware refuses a bad retry count and block condition where it is built ([`7043f51`](https://github.com/internetdata/sdk-python-django/commit/7043f51b6381b32b36bca6b4aa4c5abd58763bcf))

## 2.0.5 - 2026-12-11

### Features

- Require internetdata 3.4.0: allow_bots sends the User-Agent of 19 more named crawlers ([`8277c12`](https://github.com/internetdata/sdk-python-django/commit/8277c12a345f29bd6aab40c38cb5c5bcd15a75df))

## 2.0.4 - 2026-12-08

### Fixes

- Require internetdata 3.3.1: allow_bots sends the User-Agent of 36 more named crawlers ([`f9b145e`](https://github.com/internetdata/sdk-python-django/commit/f9b145e5b2f2ff9b5ccdf400500b64ef6449d756))

## 2.0.3 - 2026-12-07

### Features

- Require internetdata 3.3.0: a spent quota's 429 is logged once a minute ([`f1d5b6f`](https://github.com/internetdata/sdk-python-django/commit/f1d5b6f65cde3ede9be6b089c7dcccf83cc04115))

## 2.0.2 - 2026-12-05

### Features

- Require internetdata 3.2.0: is_ispproxy and ispproxy ([`6909de2`](https://github.com/internetdata/sdk-python-django/commit/6909de2b094e9f9a381233eb78fb38a4f551d543))

### Fixes

- Docs: a free key answers the basics on its quota ([`14e9a3f`](https://github.com/internetdata/sdk-python-django/commit/14e9a3fabf5023bd8e3ee6e5ee5ce295ddbe31fb))

## 2.0.1 - 2026-12-03

### Features

- Require internetdata 3.1.0: reverse_ip, reverse_asn, reverse_ns, reverse_mx and a domain's company ([`369931c`](https://github.com/internetdata/sdk-python-django/commit/369931cf6593fc6a946d72ace2e6b07b66a45b1a))

## 2.0.0 - 2026-11-29

### Breaking changes

- Require internetdata 3.0.0: a capped answer fails the lookup, logged once a minute ([`3d599e2`](https://github.com/internetdata/sdk-python-django/commit/3d599e269ed11fd4ddeb2008c43e725545fa98ca))

## 1.1.4 - 2026-11-29

### Features

- Require internetdata 2.24.0: a lookup answer without company and abuse reads ([`c286ab3`](https://github.com/internetdata/sdk-python-django/commit/c286ab32e1585d26afc83eb870873594d5a82856))

## 1.1.3 - 2026-11-28

### Features

- Require internetdata 2.23.0: allow_bots sends only a crawler's User-Agent, at most four an address ([`2000dc1`](https://github.com/internetdata/sdk-python-django/commit/2000dc1c93fb5a6a58151f648e604c8fc8a376b9))

## 1.1.2 - 2026-11-27

### Features

- Require internetdata 2.22.0: a keyless answer without the AS's type reads ([`08945cd`](https://github.com/internetdata/sdk-python-django/commit/08945cd76e25f9ffbaf7662ddf0db3268eebce02))

## 1.1.1 - 2026-11-26

### Features

- Require internetdata 2.21.0: a keyless answer without the bot, carrier, satellite and service flags reads ([`8bb6f0b`](https://github.com/internetdata/sdk-python-django/commit/8bb6f0bdf44891b61ab55cd0962d1ec3ef3148d4))

## 1.1.0 - 2026-11-25

### Features

- Require internetdata 2.20.0: a user agent with a lookup, and allow_bots in the middleware core ([`b14139c`](https://github.com/internetdata/sdk-python-django/commit/b14139c538c83f1539d18f2dec31cb4e39feab47))
- Let a verified crawler through with allow_bots ([`69355e6`](https://github.com/internetdata/sdk-python-django/commit/69355e68d2cc5eb4fbf36457180107f7f4f4569d))

## 1.0.8 - 2026-11-24

### Features

- Require internetdata 2.19.0: a block condition matches any element of a list member ([`b648ad5`](https://github.com/internetdata/sdk-python-django/commit/b648ad5eea7b02818bbde510438eab40be54ccb7))

## 1.0.7 - 2026-11-23

### Fixes

- Require internetdata 2.18.1: whose operator an unverified bot names ([`b92ac6f`](https://github.com/internetdata/sdk-python-django/commit/b92ac6ffbeecf385e0b124dac24ea992bef97467))

## 1.0.6 - 2026-11-22

### Features

- Require internetdata 2.18.0: whether a bot uses an address, and whose ([`8048709`](https://github.com/internetdata/sdk-python-django/commit/8048709ffc40e0e36ab7852bcacb6381dabb88d0))

## 1.0.5 - 2026-11-20

### Features

- Require internetdata 2.17.0: a paid domain answer's hosting, co-hosted domains, home page, redirects and backlinks ([`5e225a9`](https://github.com/internetdata/sdk-python-django/commit/5e225a963108481398382ace9dbc9391c4fb2987))

## 1.0.4 - 2026-11-20

### Features

- Require internetdata 2.16.0: a tier, standing, license type, format or outcome the API adds reads as served ([`3502f2d`](https://github.com/internetdata/sdk-python-django/commit/3502f2da6db7da117e6d270e2a5998bee09ecaef))

## 1.0.3 - 2026-11-19

### Fixes

- Require internetdata 2.15.2: a reduced answer is cached a minute at most ([`30ff032`](https://github.com/internetdata/sdk-python-django/commit/30ff032f4eab2163d3e36be9734f68384017fb00))

## 1.0.2 - 2026-11-19

### Fixes

- Require internetdata 2.15.1: cap_reached on a paid answer past its overage cap ([`f25d51a`](https://github.com/internetdata/sdk-python-django/commit/f25d51a780e71773d5e6ac572e84577dc767db3f))

## 1.0.1 - 2026-11-14

### Fixes

- Require internetdata 2.12.1: a 403 can mean the key lacks the ip.lookup scope ([`6b8bf50`](https://github.com/internetdata/sdk-python-django/commit/6b8bf5023bad783e237a96667efb3d50063d5598))

## 1.0.0 - 2026-11-14

### Features

- Attach the visitor's InternetData record to every request as `request.internetdata`: the location, the network and the company behind the address, and the anonymity and hosting flags your plan serves ([`c47a7c1`](https://github.com/internetdata/sdk-python-django/commit/c47a7c186f1b126400bbb6e1163069acafde33a4))
- Refuse a request with a `block_condition` in `settings.INTERNETDATA`, written in the shape of a result, by country, network type, anonymity or any other member, with 403 or an `on_blocked` of your own ([`c47a7c1`](https://github.com/internetdata/sdk-python-django/commit/c47a7c186f1b126400bbb6e1163069acafde33a4))
- Refuse one view with the `block_if` decorator, sync or async, judging the answer the middleware already attached ([`c47a7c1`](https://github.com/internetdata/sdk-python-django/commit/c47a7c186f1b126400bbb6e1163069acafde33a4))
- Choose where the client address comes from: `REMOTE_ADDR` by default, `xff_ip_selector`, `header_ip_selector` for a header your edge writes, or a callable of your own ([`c47a7c1`](https://github.com/internetdata/sdk-python-django/commit/c47a7c186f1b126400bbb6e1163069acafde33a4))
- Fail open on any lookup failure unless `fail_closed` is set, with a 2.5 s bound, no retry and a cache by default ([`c47a7c1`](https://github.com/internetdata/sdk-python-django/commit/c47a7c186f1b126400bbb6e1163069acafde33a4))
