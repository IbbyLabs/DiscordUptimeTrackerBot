# Changelog

## [0.16.2](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.16.1...v0.16.2) (2026-12-23)


### Bug Fixes

* **alerts:** retry an alert for each server that missed it ([1db4fb2](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/1db4fb2ac1ba89af4361ab012bfbc48382cb7be4))

## [0.16.1](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.16.0...v0.16.1) (2026-12-20)


### Bug Fixes

* **alerts:** run one status check at a time ([ceff559](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/ceff5591adc44c4a1bb2288cd04d138618bbea17))

## [0.16.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.15.1...v0.16.0) (2026-12-17)


### Features

* **setup:** guided setup wizard for boards and alerts with mixed scopes ([4de1d30](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/4de1d30f45fa23db28654903168d4d964399b268))


### Bug Fixes

* say when the bot cannot post in the channel a setup runs in ([a29c718](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/a29c718e33e9dc323a00f436b97f3d80e068602c))
* **setup:** refuse picks another setup already tracks ([c046afc](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/c046afcfb9b07281ece3c42e32fc9b18c27fdeab))

## [0.15.1](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.15.0...v0.15.1) (2026-12-17)


### Bug Fixes

* cap single-service boards and alerts at 10 per server ([34324ca](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/34324cafb6b1023f59a74c49d8a85672e291c4e8))

## [0.15.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.14.1...v0.15.0) (2026-12-17)


### Features

* pin a board or send alerts for one service ([5feaf9a](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/5feaf9a9b489c14dfdaa645304ca3fa3b1cb66fe))

## [0.14.1](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.14.0...v0.14.1) (2026-12-15)


### Bug Fixes

* pause panels in channels Discord refuses ([085b5fd](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/085b5fd057ed59428766a2cdacc7cac2876e3949))

## [0.14.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.13.2...v0.14.0) (2026-12-03)


### Features

* say when a recovering service started responding ([bb9150e](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/bb9150e00842280f3553569ebebaeda28914ed80))


### Bug Fixes

* count a down span in the minutes its times show ([2423135](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/2423135e2e5e834c84c41c847217498c0b055c12))

## [0.13.2](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.13.1...v0.13.2) (2026-12-02)


### Bug Fixes

* **board:** word degraded services the way the status page does ([80b6854](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/80b685403deca42d917a29a706e98904c8d6403f))
* **deps:** require babel 2.19 for the catalogues' CLDR plural rules ([e904d0b](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/e904d0b4e7852538fdca0fc1645152f009d3b5a7))

## [0.13.1](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.13.0...v0.13.1) (2026-12-02)


### Bug Fixes

* **i18n:** keep the percent sign out of the 30-day uptime string ([484524e](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/484524ee0aed1af90ba998ccee1188b774118972))

## [0.13.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.12.3...v0.13.0) (2026-12-02)


### Features

* **emoji:** add the kit's app emoji and a script to upload them ([f977ddb](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/f977ddb0c36872ce4c25c76106dcdbd26d283f91))
* **ui:** name the affected services under the board's operator note ([f6cc912](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/f6cc912004e99006654e52c94346e66ea712bb1a))
* **ui:** redesign the bot's messages on the IbbyLabs kit ([95a6f0b](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/95a6f0bea645284b8ea201f5a2006f040c803297))


### Bug Fixes

* **i18n:** correct Polish check counts and Chinese affects line ([9ee4560](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/9ee4560dc3c660204bf34f4303146f015ad2e967))
* **i18n:** translate the redesign's strings in every locale ([d9552c9](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/d9552c9ed6b859340c84b747a7fa43361f19508a))
* **ui:** fit every message by measurement and harden Details buttons ([d7c52f9](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/d7c52f94059681f7b7a5468b1c98068be1cc24c9))
* **ui:** keep operator notes whole and inside the size fit ([ac892b3](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/ac892b3659ee9227aa754e6956232bee8185efd2))
* **ui:** show both a check error and a degraded reason on the host view ([ea6534c](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/ea6534c21cc12412ce91ff7f17809b0c88dfa472))
* **ui:** tighten error replies, percent and time parsing, emoji upload ([7be05cc](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/7be05ccac9747c403854195bc3c479fc056e99fd))

## [0.12.3](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.12.2...v0.12.3) (2026-11-28)


### Bug Fixes

* **i18n:** match each catalogue's plural rule to current CLDR ([4faaee4](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/4faaee4d5ff1f58af424d81433f04caf2ae032f5))
* **panels:** pause pinning in a channel that refuses it ([fe9f7cf](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/fe9f7cfe2cf430c7558e77b6186ffd73b8db173a))

## [0.12.2](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.12.1...v0.12.2) (2026-10-21)


### Bug Fixes

* **alerts:** keep the status loop alive and retry undelivered alerts ([be33880](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/be338809fb505404380f1172289acc808281fc11))

## [0.12.1](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.12.0...v0.12.1) (2026-08-25)


### Bug Fixes

* **alerts:** keep a service hidden from the status page out of the channel ([73c1bd8](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/73c1bd8bccd0c0387ddc38e2c99cb32fddf82e1e))

## [0.12.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.11.2...v0.12.0) (2026-08-24)


### Features

* **i18n:** let a locale place its own percent sign and decimal mark ([86ae78f](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/86ae78fcfcb386f68c726fb5af7e303aec8f372b))

## [0.11.2](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.11.1...v0.11.2) (2026-08-24)


### Bug Fixes

* **i18n:** keep the percent sign out of a translatable string ([a66b67c](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/a66b67cc603d82cbd9da0a2657afe46416fbeb88))

## [0.11.1](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.11.0...v0.11.1) (2026-08-24)


### Bug Fixes

* **i18n:** render the persistent panels in the guild's language ([6b811b4](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/6b811b48a584b91367ae4e5c6c9376b2ca574b3a))
* **i18n:** translate the uptime percentage, and let the scanner see it ([7b208b9](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/7b208b96d2d88f5984e3a1d26492d865b02af670))
* **uptime:** offer Language in /tracker set ([72edc73](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/72edc73fdd54df7838cf04ea19876e3271933b33))

## [0.11.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.10.0...v0.11.0) (2026-08-23)


### Features

* **i18n:** add Japanese and Indonesian catalogues ([4e99006](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/4e99006876de668c277d1810c3d8fd68de6c5331))

## [0.10.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.9.0...v0.10.0) (2026-08-23)


### Features

* **i18n:** add Simplified and Traditional Chinese catalogues ([f81a842](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/f81a84278d36d760cd570d7f1e815da619101bc2))

## [0.9.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.8.8...v0.9.0) (2026-08-23)


### Features

* **i18n:** add a European Portuguese catalogue ([8065b56](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/8065b56902b6eed0ce0c0c91d2cae06427fb8d6e))
* **i18n:** add a Polish catalogue, machine drafted and unreviewed ([c9d96cc](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/c9d96ccc27c394ff5d24b02bbc36a4d6cd835444))
* **i18n:** add the catalogue machinery and its two guard tests ([c0127e2](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/c0127e26ec1c47526df96f86ec61838babcc8f5f))
* **i18n:** give every rendered layout a translator ([33ae18f](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/33ae18f055b589fd54574dceb5b8b2431264a72d))
* **i18n:** localise command descriptions and choice names ([26a0f1d](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/26a0f1d9afb80ae3087689aa8b68459d0c1cc847))
* **i18n:** resolve a language per guild and add the translation runtime ([6905589](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/6905589be60f0abad78821e5e8dbee941ce82690))
* **i18n:** translate board lines, outage lines and setting labels ([40bbdf0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/40bbdf07cbdcda1c66440d25fa886314e1275d33))
* **i18n:** translate command responses and setting validation ([8072fae](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/8072fae5ef251f66c5d8c502fbb6b28a6e18a278))
* **i18n:** translate the board, the panel and the about card ([456be48](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/456be484185635ab9ca4a6edfcd3d63d082a6018))
* **i18n:** translate the bot into seven more languages ([eefe449](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/eefe4499c873a69d8cf2d45b450f92a3557eb646))
* **i18n:** translate the outage alerts per guild ([47d3ed0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/47d3ed0dc39279d82fdbf006059c4a26b7db59f7))
* **i18n:** translate the remaining status layout strings ([d0cb6fe](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/d0cb6fe39b0b9a4cb842025a5414e538bb679432))
* **panels:** delete the pin notice Discord posts for a pinned panel ([0f72934](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/0f729349b2ad11f4a80c72f2ae4f584315e6a43b))
* **settings:** accept any language with a catalogue ([b70aac7](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/b70aac7b950fbedd3f82fe407bb779c60a654338))


### Bug Fixes

* **i18n:** drop the number from the singular of the checks caption ([e45293b](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/e45293bdc93eb0e20ca34e77e62d34b73db548d3))
* **i18n:** key a plural entry by its singular, as a catalogue does ([ab4887f](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/ab4887f28cdbdf2387d9471d2d66ad4eabf1661e))
* **i18n:** say the incidents command affects services, not who ([d623e91](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/d623e91554967c1384cbb5329ae985e7bf105f32))
* **i18n:** take a Polish speaker's corrections to the catalogue ([fd89950](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/fd89950fc4aa91420a211556fdcffea5ec59b796))
* **i18n:** translate the board fallback, group names and command replies ([901ab87](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/901ab87c385fbce4988c637f24d3e35295447fde))
* **i18n:** translate the fallback name in the detail lines ([bc39307](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/bc3930711962a4ef4910cf6b4efc882a8d4a66d2))
* **i18n:** use one spelling of a service state across both surfaces ([0763318](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/076331803cc02000258675427dc14436fe2deaae))

## [0.8.8](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.8.7...v0.8.8) (2026-08-23)


### Bug Fixes

* **alerts:** announce every outage the page holds, not only long ones ([41b5f15](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/41b5f157c147361933aabc11b93b93ef113c7320))
* **alerts:** wait 30 minutes before announcing an outage ([06bf509](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/06bf5097a89dc1f537b5bbad7155d83a902bdd93))

## [0.8.7](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.8.6...v0.8.7) (2026-08-22)


### Bug Fixes

* **board:** mark a floored outage start as approximate ([6ba4dc6](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/6ba4dc64e6de39127e05397aaf4b2776f40ee1e5))

## [0.8.6](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.8.5...v0.8.6) (2026-08-22)


### Bug Fixes

* **board:** name the staleness threshold rather than a check interval ([b5c9c36](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/b5c9c36493b169c0add42802c5fac9b8be3d557c))

## [0.8.5](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.8.4...v0.8.5) (2026-08-22)


### Bug Fixes

* **board:** follow the page's headline rather than assuming an all-clear ([1338d44](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/1338d44cb7f4b7a439a80e868006445716dc5eb8))
* **board:** follow the page's wording and tone for an impacted estate ([e653ff5](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/e653ff5db327fc9c81b0b3b17850d9621ec47a21))

## [0.8.4](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.8.3...v0.8.4) (2026-08-22)


### Bug Fixes

* **tracker:** say when the status page has stopped updating ([95e9ed7](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/95e9ed7a69484f230a7e7a1eb517b12131aaac79))

## [0.8.3](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.8.2...v0.8.3) (2026-08-22)


### Bug Fixes

* **tracker:** make the board heading count recovering separately ([493a05d](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/493a05d3015ec50fd4405d8737f05c0c9e70157a))

## [0.8.2](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.8.1...v0.8.2) (2026-08-22)


### Bug Fixes

* **tracker:** stop calling a recovering service not responding (BUG-269) ([521026a](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/521026a28572da2771b3282dcde16be7370c2033))

## [0.8.1](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.8.0...v0.8.1) (2026-08-22)


### Bug Fixes

* **tracker:** pin a panel that already exists ([464bc40](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/464bc4005c70f88cb9cd811d13f016bc9dd7dc33))

## [0.8.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.7.1...v0.8.0) (2026-08-22)


### Features

* **tracker:** pin the panels, and post known issues only when set ([a582102](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/a5821025cbdc03822dd1852e36dcb99cf583fd99))
* **tracker:** point transient alerts at the pinned panels ([81bfc42](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/81bfc422d7b4e38e7bfdbebed9b514a6ff421dd7))
* **tracker:** read the page's verdict, group states and section order ([2189873](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/21898730ca5201d4364158117bbdf535eff6cd8e))

## [0.7.1](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.7.0...v0.7.1) (2026-08-22)


### Bug Fixes

* **tracker:** fetch the incident history in one request ([b725409](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/b725409b9e181ecabe0c6648a6140322e67acb26))
* **tracker:** say how many major outages the panel leaves out ([eea7b39](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/eea7b396ff2d1aabb836ac6eb6a1d07f6a4118b1))


### Code Refactoring

* **tracker:** read the label the status page publishes ([77d32c7](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/77d32c7))

## [0.7.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.6.0...v0.7.0) (2026-08-22)


### Features

* **alerts:** drive announcements from the page's incidents ([b65605f](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/b65605f183a48d5b1768ff8af2e073e7a0a06e19))
* **tracker:** credit IbbyLabs on the board and add /about ([0c3a94f](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/0c3a94f1fe589c7a0af64b80a4293dc13cdc20c7))
* **tracker:** keep three panels current in the alert channel ([8c69aa5](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/8c69aa52f2b1962d30c668eae7983eea31f1f3dc))
* **tracker:** list the outages the status page calls major ([3479c0f](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/3479c0f98b9d65fd108967c0b3654b3a27b63a08))
* **tracker:** read incident history from the status page ([236bffa](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/236bffa68e690fd04c4874f7f4198d4a077b6caa))
* **tracker:** show how an incident went, not just when it opened ([1c6cfa3](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/1c6cfa312366465e24ebd617f0162fd4477b9238))
* **tracker:** show the status page bulletin on the board ([9145f6f](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/9145f6f78a6a96bf16520666e396b60ea850d728))


### Bug Fixes

* **alerts:** keep the suppression list on the page-driven path ([8fa072f](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/8fa072f6a5de1ab5e00da67c713b23f17f25a370))
* **alerts:** name the services still down when an incident closes ([359a427](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/359a42747faa2a520f4c130185e7d6da8f6bd5bc))
* **alerts:** take the all-clear from the status payload ([e0d104d](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/e0d104d69ae96b00c37514f2e8e221835263751b))
* **bot:** read the version release-please maintains ([6b4823a](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/6b4823a27dd542431cfcc17c2eab5ea6dd24df0d))
* **tracker:** count a bouncing service once, under Unstable ([7922081](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/7922081971e45515464410035ef9aa426a57940d))
* **tracker:** delete the panels and board when tracking stops ([afc6969](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/afc69694d5d780d6824ef7c8882bff154cbae74a))
* **tracker:** report a service that is failing as down ([7ade053](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/7ade0531b5c1f5d4af7af7da8cea4dcd4abeb22e))

## [0.6.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.5.0...v0.6.0) (2026-08-21)


### Features

* **tracker:** count unstable services on the board ([d8bb51f](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/d8bb51ff24a65b7e4982c8d3b9cdd7be3b771fd8))

## [0.5.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.4.0...v0.5.0) (2026-08-21)


### Features

* **bot:** report tracked services in the presence ([bce2ea0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/bce2ea075d13ef37bfa3c2f28d97ae6d15ae7b33))

## [0.4.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.3.0...v0.4.0) (2026-08-21)


### Features

* **alerts:** make the incident the unit rather than the service ([06528fc](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/06528fc07eaee066ccf955ca06379aaadb72d260))
* **tracker:** add /incidents for recent outage history ([a1a48d0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/a1a48d0e59ae4c929b96897e6f48b34f5f0771f0))
* **tracker:** show active outages at the top of the board ([e5e4bc7](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/e5e4bc76293aef652f161db2807808d26c2a4b07))


### Bug Fixes

* **alerts:** count only services the payload still carries ([348d6b8](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/348d6b892bdf4bc37ae28581e6dd0aa3287b2eac))
* **tracker:** render /incidents as a chunked container ([e3c7c3c](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/e3c7c3c66f8415ec4aed1f7522ffab694761ff27))

## [0.3.0](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/compare/v0.2.0...v0.3.0) (2026-08-21)


### ⚠ BREAKING CHANGES

* drop the prefix commands and the Message Content intent

### Features

* **alerts:** announce only crossings of the down boundary ([af60d32](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/af60d3213f85b99148dfc0ae6129853e0a33125b))
* drop the prefix commands and the Message Content intent ([168e6de](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/168e6de1af3beda57445f09401cfbc9edd7c6fcb))
* **tracker:** add /status with group, host and state views ([4f96ae6](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/4f96ae6ab4f774497f9722a0cf348f4854c464b1))
* **tracker:** hide the tracker group from members without Manage Server ([657ab3c](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/657ab3ceee4a4f863689829322edbb505b910dcb))
* **tracker:** per-guild status emoji and page URL ([b068ed6](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/b068ed6d6c461338bee557387cc949898d41eb02))
* **tracker:** rate limit /tracker refresh per guild ([03d1903](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/03d1903047209949ccc103a8abc9d27c70cd6fb7))
* **tracker:** render tracker messages with Components V2 ([5ca01c3](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/5ca01c3df9b2727b965440e49294bf095ed52219))


### Bug Fixes

* **alerts:** keep maintenance out of the alert boundary ([b0ce0e6](https://github.com/IbbyLabs/DiscordUptimeTrackerBot/commit/b0ce0e6cf6dd6a07a8876cf08f8fd4a5a0da7a49))

## 0.2.0 - 2026-05-24

Initial tracked release changes:

- feat(uptime): add status alerts and automate releases
- chore: tighten linting and typing
- feat: bootstrap DiscordUptimeTrackerBot

# Changelog
