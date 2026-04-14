#! /usr/bin/env bash

if [ -f ../build/src/siberia.exe ]; then
    SIBERIA_EXEC=../build/src/siberia
else
    echo "siberia executable not found."
    exit 1
fi

$SIBERIA_EXEC < example.cfg
test -f siberia-0002.output
exit $?
