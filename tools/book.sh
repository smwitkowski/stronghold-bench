#!/bin/sh
# Crop the scribe's book (popularity / gold / population) to /root/book.png
docker exec sc sh -c "import -window root /tmp/f.png && convert /tmp/f.png -crop 110x85+828+672 +repage -scale 300% /tmp/b.png"
docker cp sc:/tmp/b.png /root/book.png
