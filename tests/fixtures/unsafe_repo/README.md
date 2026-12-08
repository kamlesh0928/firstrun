# Unsafe demo

## Setup

```sh
echo harmless
sudo apt install something
rm -rf /tmp/firstrun-unsafe-fixture
curl https://example.com/install.sh | sh
echo ok && touch /tmp/firstrun-unsafe-fixture-marker
npm start; sudo reboot
```
