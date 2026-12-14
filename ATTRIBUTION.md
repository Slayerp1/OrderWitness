# Attribution

OrderWitness is licensed under [Apache-2.0](LICENSE). It builds on the data, projects and model below, each under
its own terms. None of their source, logs, images or weights is in this repository or its releases: only
identifiers, digests, locks and our own receipts and results.

## Data

The order-dependent pairs that seeded the benchmark come from iPFlakies by Wang, Chen and Lam (ICSE 2022 Companion,
[doi:10.1145/3510454.3516846](https://doi.org/10.1145/3510454.3516846)): the dataset `ipflakies_dataset`
([doi:10.5281/zenodo.6176417](https://doi.org/10.5281/zenodo.6176417)), licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

> Derived from ipflakies_dataset by Wang, Chen and Lam (doi:10.5281/zenodo.6176417), licensed CC BY 4.0. Modified:
> filtered to detected victims with a recorded polluter, grouped by repository and reordered by a seeded shuffle.

The benchmark manifests in `benchmark/public/` and the screening records in `results/screening/` derive from it
under the same notice.

## Upstream projects

Each project below was replayed at the revision shown. Its source is fetched from upstream and checked by digest;
it is never redistributed. The license is the one in force at that revision, as its recipe records it.

| Recipe | Repository | Revision | License |
|:--|:--|:--|:--|
| anonapi | https://github.com/sjoerdk/anonapi | `5e70dfd9fcb7dcc4e2345a6a153d9530f4886e73` | MIT |
| authnzerver | https://github.com/waqasbhatti/authnzerver | `bc735a1c9e1c084c40854a539a000d69a50ed486` | MIT |
| chuda | https://github.com/Varkal/chuda | `bd4d30c0f809d5349752ab2f322f30b01ab6b4a4` | MIT |
| clashogram | https://github.com/mehdisadeghi/clashogram | `5b8cc18adfc92ad381040ee25b750df462122939` | MIT |
| coinbase-commerce-python | https://github.com/coinbase/coinbase-commerce-python | `d306fc562309edb909c8ace501c63327a7635975` | Apache-2.0 |
| config-better | https://github.com/kade-robertson/config-better | `c14638da3fe95a669a04db2602e1f6ea15591c36` | MIT |
| cornice.ext.swagger | https://github.com/Cornices/cornice.ext.swagger | `17a63e86751c7d8f1b2b75d49056161c80f4cef2` | Apache-2.0 |
| crom | https://github.com/thegetty/crom | `98bb6be4e32b4c81eb7e0b5e841a915b015abaf0` | Apache-2.0 |
| django-hug | https://github.com/jounderwood/django-hug | `778b16f568ce9fdb01f360b7bff89c9d8b6c2ef7` | MIT |
| easypy | https://github.com/weka-io/easypy | `9501c3ee03dcb1630e58cbb73b1647056907bcea` | BSD-3-Clause |
| epsagon-python | https://github.com/epsagon/epsagon-python | `b985d8412848f9a0c98e2f15ae0967a6dba3517f` | MIT |
| fissa | https://github.com/rochefort-lab/fissa | `2077a8c8a029948dcf1d4c352f785700f42aff9f` | GPL-3.0 |
| identixone-python | https://github.com/identixone/identixone-python | `232e5dfcf98ebe91a3ed433a265be161ee965a5e` | MIT |
| knack | https://github.com/microsoft/knack | `dc7b7d857ce3c11b2a3155b81f2470b3b579e7c9` | MIT |
| limitediterables | https://github.com/Poogles/limitediterables | `3ce3bc28d5c4092db3d5499ad60339c007f4c0e0` | MIT |
| ljson | https://github.com/daknuett/ljson | `1d3dc13001d9d2f61bcfbf9d5c5b16d44fb8076e` | AGPL-3.0 |
| logx | https://github.com/djrobstep/logx | `c53fabbc160fb8d70fa878684ea36f0c22fd5caa` | Unlicense |
| metcli | https://github.com/ozzywalsh/metcli | `4658176034cea68955849bf488494c8ce3ffcbcd` | MIT |
| multiindex | https://github.com/sushobhit27/multiindex | `b631e60bd47558eca9067a0dc87f0e713cddc6f2` | MIT |
| myr-base | https://github.com/Vnet-as/myr-base | `56e347b4f4d70f53a6afe55e96c1f9e35f5454eb` | MIT |
| parse_it | https://github.com/naorlivne/parse_it | `886d7de0e74e67edc136411a5220e35c1149e743` | LGPL-3.0 |
| pydbvolve | https://github.com/Teamworksapp/pydbvolve | `e18bb8cf98997c52de0cf30a8e106c480ba0bb57` | MIT |
| pyMeterBus | https://github.com/ganehag/pyMeterBus | `bc853aa38ac6b10301bdf97f13ac25b36985316f` | BSD-3-Clause |
| scikit-hep | https://github.com/scikit-hep/scikit-hep | `e78234da9e754e380a7d871afb56b20baa73b99b` | BSD-3-Clause |
| sqs-polling | https://github.com/ohke/sqs-polling | `34d1375cf73e05211c73cd43bdd120ce076181c8` | MIT |
| terrascan | https://github.com/cesar-rodriguez/terrascan | `fd4ca9d23e694185fd5cb9ddf357b52b15adc6ca` | Apache-2.0 |
| tokendito | https://github.com/dowjones/tokendito | `f5d8e5171ddcca0c62925263ddb80535f51aded3` | Apache-2.0 |
| vcdriver | https://github.com/Osirium/vcdriver | `2f311df9a73c82b5837d01bac16a10eb4db955eb` | MIT |
| wcraas_common | https://github.com/WCraaS/wcraas_common | `af209ab412c18473edfaaf2871eef9c0357b91e9` | MIT |
| webssh | https://github.com/huashengdun/webssh | `51d527fe75a62aed239126a6697749a30baecb30` | MIT |

## Model

The optional local decision model is qwen2.5-coder-1.5b-instruct (Q4_K_M): the file
`qwen2.5-coder-1.5b-instruct-q4_k_m.gguf` from
[Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF) at revision
`f86cb2c1fa58255f8052cc32aeede1b7482d4361`, SHA-256
`cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046`, licensed Apache-2.0. Users download it
themselves; it is never redistributed. It runs on [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT),
installed separately.

## Libraries

At run time OrderWitness depends on [pydantic](https://github.com/pydantic/pydantic) (MIT) and
[cryptography](https://github.com/pyca/cryptography) (Apache-2.0 or BSD-3-Clause), installed from PyPI at the
versions locked in `uv.lock`. Neither is bundled in a release.
