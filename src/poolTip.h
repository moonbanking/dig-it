#ifndef NERDMINER_POOLTIP_H
#define NERDMINER_POOLTIP_H

// What a mining.notify says about the newest block of the chain: its height
// (the coinbase starts with the height of the block being mined, BIP34) and
// its hash. Plain C, no Arduino, so it can be checked on a PC.

#include <stdint.h>
#include <string.h>

static inline int pt_nibble(char c)
{
  return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
}

// Height of the newest block, i.e. one less than the block the job is for.
// 0 if coinb1 does not start as expected.
static inline uint32_t pt_tipHeight(const char *coinb1)
{
  // version (4 bytes), input count (1), null outpoint (36), script length (1),
  // then the height: a length byte and that many bytes, lowest first
  const size_t at = (4 + 1 + 36 + 1) * 2;
  if (strlen(coinb1) < at + 2 + 8 || strncmp(coinb1 + 8, "01", 2) != 0)
    return 0;
  if (coinb1[at] != '0' || (coinb1[at + 1] != '3' && coinb1[at + 1] != '4'))
    return 0;
  const int bytes = coinb1[at + 1] - '0';
  uint32_t height = 0;
  for (int i = bytes - 1; i >= 0; i--)
  {
    const int hi = pt_nibble(coinb1[at + 2 + 2 * i]), lo = pt_nibble(coinb1[at + 3 + 2 * i]);
    if (hi < 0 || lo < 0)
      return 0;
    height = height << 8 | (uint32_t)(hi << 4 | lo);
  }
  return height ? height - 1 : 0;
}

// The previous block's hash as block explorers write it, from the form
// Stratum sends (the same eight 4-byte words in the opposite order).
static inline void pt_blockHash(const char *prevhash64, char out[65])
{
  for (int w = 0; w < 8; w++)
    memcpy(out + 8 * w, prevhash64 + 8 * (7 - w), 8);
  out[64] = 0;
}

#endif // NERDMINER_POOLTIP_H
