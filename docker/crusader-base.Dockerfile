# Private image: Crusader 1.41 under 32-bit Wine on a virtual display. Never push it publicly.
#   docker build --build-context game=/root/games/crusader --build-context ucp3=/root/ucp3/x \
#     --build-context bridge=bridge -t crusader-base:1.41 -f docker/crusader-base.Dockerfile .
# ucp3 is UCP3-3.0.7-77c6accf14.zip (sha256 a979816e...c105) from the UnofficialCrusaderPatch3 releases, unzipped.
FROM debian:bookworm-slim
RUN dpkg --add-architecture i386 && apt-get update && apt-get install -y --no-install-recommends \
      wine wine32:i386 libgl1:i386 libgl1-mesa-dri:i386 libglx-mesa0:i386 xvfb x11vnc xdotool imagemagick procps ca-certificates \
      python3 python3-pip \
    && rm -rf /var/lib/apt/lists/* \
    && pip3 install --no-cache-dir --break-system-packages starlette uvicorn
ENV WINEPREFIX=/wine WINEARCH=win32 WINEDEBUG=-all DISPLAY=:99
RUN Xvfb :99 -screen 0 1024x768x16 & sleep 1 && wineboot -i && wineserver -w \
    && wine reg add "HKCU\\Software\\Wine\\Drivers" /v Audio /d "" /f && wineserver -w \
    && rm -f /tmp/.X99-lock /tmp/.X11-unix/X99  # no sound card in a container
COPY --from=game / /opt/crusader/
# Same as UCP3's install.bat: keep the real binkw32.dll, put UCP3's loader in its place.
COPY --from=ucp3 / /opt/crusader/
RUN cd /opt/crusader && mv binkw32.dll binkw32_real.dll && cp binkw32_ucp.dll binkw32.dll
COPY --from=bridge ucp3/ucp-config.yml /opt/crusader/
COPY --from=bridge ucp3/bench-bridge-0.1.0 /opt/crusader/ucp/modules/bench-bridge-0.1.0/
COPY --from=bridge . /opt/bench/bridge/
RUN --mount=type=bind,source=scripts/check-saves.py,target=/check-saves.py cd /opt/bench && python3 /check-saves.py
# Wine's Documents directory is /root.
COPY --from=bridge ["saves/", "/root/Stronghold Crusader/Saves/"]
RUN chmod 600 /opt/bench/bridge/log.key
ENV DATA_DIR=/var/lib/bench
COPY docker/run.sh /run.sh
WORKDIR /opt/crusader
EXPOSE 5900 8000
CMD ["/run.sh"]
