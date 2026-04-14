#! /usr/bin/env bash

if [ -f ../build/src/siberia.exe ]; then
    SIBERIA_EXEC=../build/src/siberia
else
    echo "siberia executable not found."
    exit 1
fi

$SIBERIA_EXEC < default.cfg
test -f siberia-0001.output
exit $?
