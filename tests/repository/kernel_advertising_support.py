"""Authored C stubs for the isolated advertising request-builder regression."""
HARNESS = r'''
/* Isolated request-builder probe. No controller, kernel or radio is used. */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint8_t __u8;
#define __packed __attribute__((packed))
#include "layout.inc"

struct fixture_data {
    u8 bytes[HCI_MAX_AD_LENGTH];
    u8 length;
};

/* A stub, not the full kernel hci_dev layout. Cache members are extracted
 * verbatim from the pinned hci_core.h; unrelated members are not simulated.
 */
struct hci_dev {
    bool enabled;
    bool extended;
    u8 before_guard[16];
#include "cache-members.inc"
    u8 after_guard[16];
    struct fixture_data primary[4];
    struct fixture_data scan[4];
    unsigned int instance_primary_calls;
    unsigned int instance_scan_calls;
    unsigned int default_scan_calls;
};

struct captured_command {
    unsigned int opcode;
    size_t size;
    u8 bytes[sizeof(struct hci_cp_le_set_ext_adv_data)];
};

struct hci_request {
    struct hci_dev *hdev;
    unsigned int count;
    struct captured_command commands[4];
};

_Static_assert(sizeof(struct hci_cp_le_set_ext_adv_data) == 35, "pinned extended primary layout");
_Static_assert(sizeof(struct hci_cp_le_set_ext_scan_rsp_data) == 35, "pinned extended response layout");
_Static_assert(sizeof(struct hci_cp_le_set_adv_data) == 32, "pinned legacy primary layout");
_Static_assert(sizeof(struct hci_cp_le_set_scan_rsp_data) == 32, "pinned legacy response layout");
_Static_assert(sizeof(((struct hci_dev *)0)->adv_data) == HCI_MAX_AD_LENGTH, "primary cache bound");
_Static_assert(sizeof(((struct hci_dev *)0)->scan_rsp_data) == HCI_MAX_AD_LENGTH, "response cache bound");
_Static_assert(sizeof(((struct hci_cp_le_set_ext_adv_data *)0)->data) == sizeof(((struct hci_dev *)0)->adv_data), "extended primary copy bound");
_Static_assert(sizeof(((struct hci_cp_le_set_ext_scan_rsp_data *)0)->data) == sizeof(((struct hci_dev *)0)->scan_rsp_data), "extended response copy bound");

static void stub_error(void)
{
    fputs("{\"stub_error\":true}\n", stderr);
    exit(2);
}

static bool hci_dev_test_flag(struct hci_dev *hdev, int flag)
{
    if (flag != HCI_LE_ENABLED)
        stub_error();
    return hdev->enabled;
}

static bool ext_adv_capable(struct hci_dev *hdev)
{
    return hdev->extended;
}

static u8 copy_fixture(struct fixture_data *fixture, u8 *output)
{
    if (fixture->length > HCI_MAX_AD_LENGTH)
        stub_error();
    memcpy(output, fixture->bytes, fixture->length);
    return fixture->length;
}

static u8 create_instance_adv_data(struct hci_dev *hdev, u8 instance, u8 *output)
{
    if (instance >= 4)
        stub_error();
    hdev->instance_primary_calls++;
    return copy_fixture(&hdev->primary[instance], output);
}

static u8 create_instance_scan_rsp_data(struct hci_dev *hdev, u8 instance, u8 *output)
{
    if (instance == 0 || instance >= 4)
        stub_error();
    hdev->instance_scan_calls++;
    return copy_fixture(&hdev->scan[instance], output);
}

static u8 create_default_scan_rsp_data(struct hci_dev *hdev, u8 *output)
{
    hdev->default_scan_calls++;
    return copy_fixture(&hdev->scan[0], output);
}

static void hci_req_add(struct hci_request *request, unsigned int opcode,
                        size_t size, const void *data)
{
    struct captured_command *command;
    if (request->count >= 4 || size > sizeof(request->commands[0].bytes))
        stub_error();
    command = &request->commands[request->count++];
    command->opcode = opcode;
    command->size = size;
    memcpy(command->bytes, data, size);
}

/* Exactly the two unchanged source functions selected for this variant. */
#include "kernel-functions.inc"

struct test_case {
    const char *name;
    bool extended;
    bool enabled;
    u8 handle;
    u8 length;
    bool cache_equal;
    unsigned int expected_count;
};

static const struct test_case cases[] = {
    {"new_equal",       true,  true,  1, 4,  true,  1},
    {"recreated_equal", true,  true,  1, 4,  true,  1},
    {"distinct_equal",  true,  true,  2, 4,  true,  1},
    {"changed",         true,  true,  1, 4,  false, 1},
    {"empty",           true,  true,  1, 0,  true,  1},
    {"default_zero",    true,  true,  0, 4,  true,  1},
    {"boundary31",      true,  true,  1, 31, true,  1},
    {"disabled",        true,  false, 1, 4,  false, 0},
    {"identical",       false, true,  1, 4,  true,  0},
    {"changed",         false, true,  1, 4,  false, 1},
    {"empty",           false, true,  1, 0,  true,  0},
    {"empty_changed",   false, true,  1, 0,  false, 1},
    {"default_zero",    false, true,  0, 4,  false, 1},
    {"disabled",        false, false, 1, 4,  false, 0}
};

static unsigned int checks;
static unsigned int failures;
static unsigned int failed_cases;

static void check(bool valid, const char *label)
{
    if (checks++)
        putchar(',');
    printf("\"%s\":%s", label, valid ? "true" : "false");
    if (!valid)
        failures++;
}

static void one(const struct test_case *test, bool response)
{
    struct hci_dev hdev;
    struct hci_request request;
    struct fixture_data *fixture;
    u8 *cache;
    u8 *cached_length;
    u8 saved_primary[HCI_MAX_AD_LENGTH];
    u8 saved_scan[HCI_MAX_AD_LENGTH];
    u8 guard[16];
    unsigned int before_failures = failures;
    unsigned int i;
    memset(&hdev, 0, sizeof(hdev));
    memset(&request, 0, sizeof(request));
    memset(guard, 0xCD, sizeof(guard));
    memcpy(hdev.before_guard, guard, sizeof(guard));
    memcpy(hdev.after_guard, guard, sizeof(guard));
    hdev.enabled = test->enabled;
    hdev.extended = test->extended;
    fixture = response ? &hdev.scan[test->handle] : &hdev.primary[test->handle];
    fixture->length = test->length;
    for (i = 0; i < test->length; i++)
        fixture->bytes[i] = (u8)(0x21 + i);
    cache = response ? hdev.scan_rsp_data : hdev.adv_data;
    cached_length = response ? &hdev.scan_rsp_data_len : &hdev.adv_data_len;
    if (test->cache_equal) {
        memcpy(cache, fixture->bytes, sizeof(fixture->bytes));
        *cached_length = fixture->length;
    } else {
        memset(cache, 0xA7, HCI_MAX_AD_LENGTH);
        *cached_length = fixture->length ? fixture->length : 1;
    }
    memcpy(saved_primary, hdev.adv_data, sizeof(saved_primary));
    memcpy(saved_scan, hdev.scan_rsp_data, sizeof(saved_scan));
    request.hdev = &hdev;
    if (response)
        __hci_req_update_scan_rsp_data(&request, test->handle);
    else
        __hci_req_update_adv_data(&request, test->handle);

    printf("{\"case\":\"%s.%s.%s\",\"checks\":{", test->extended ? "ext" : "legacy",
           response ? "scan_response" : "primary", test->name);
    checks = 0;
    check(request.count == test->expected_count, "required_command_count");
    check(!memcmp(hdev.before_guard, guard, sizeof(guard)) &&
          !memcmp(hdev.after_guard, guard, sizeof(guard)), "cache_guards");
    if (!test->enabled) {
        check(hdev.instance_primary_calls + hdev.instance_scan_calls + hdev.default_scan_calls == 0,
              "disabled_has_no_payload_callback");
        check(!memcmp(saved_primary, hdev.adv_data, sizeof(saved_primary)) &&
              !memcmp(saved_scan, hdev.scan_rsp_data, sizeof(saved_scan)), "disabled_caches_unchanged");
    } else {
        check(response ? hdev.instance_primary_calls == 0 :
                         hdev.instance_scan_calls + hdev.default_scan_calls == 0, "correct_payload_kind");
        check(response ? (test->handle ? hdev.instance_scan_calls == 1 && hdev.default_scan_calls == 0 :
                                         hdev.default_scan_calls == 1 && hdev.instance_scan_calls == 0) :
                         hdev.instance_primary_calls == 1, "correct_default_instance_callback");
    }
    if (request.count == 1) {
        struct captured_command *command = &request.commands[0];
        unsigned int opcode = test->extended ?
            (response ? HCI_OP_LE_SET_EXT_SCAN_RSP_DATA : HCI_OP_LE_SET_EXT_ADV_DATA) :
            (response ? HCI_OP_LE_SET_SCAN_RSP_DATA : HCI_OP_LE_SET_ADV_DATA);
        size_t expected_size = test->extended ?
            (response ? sizeof(struct hci_cp_le_set_ext_scan_rsp_data) : sizeof(struct hci_cp_le_set_ext_adv_data)) :
            (response ? sizeof(struct hci_cp_le_set_scan_rsp_data) : sizeof(struct hci_cp_le_set_adv_data));
        size_t offset = test->extended ? 4 : 1;
        check(command->opcode == opcode, "correct_opcode");
        check(command->size == expected_size, "exact_header_struct_size");
        check(command->bytes[offset - 1] == fixture->length, "correct_declared_length");
        check(!memcmp(command->bytes + offset, fixture->bytes, HCI_MAX_AD_LENGTH), "exact_payload_and_zero_tail");
        if (test->extended) {
            check(command->bytes[0] == test->handle, "requested_handle");
            check(command->bytes[1] == LE_SET_ADV_DATA_OP_COMPLETE &&
                  command->bytes[2] == LE_SET_ADV_DATA_NO_FRAG, "complete_no_fragment_fields");
        }
    }
    printf("},\"passed\":%s}\n", failures == before_failures ? "true" : "false");
    if (failures != before_failures)
        failed_cases++;
}

int main(void)
{
    unsigned int i;
    unsigned int count = 2 * sizeof(cases) / sizeof(cases[0]);
    printf("{\"layout\":{\"max_ad\":%u,\"ext_primary_cp\":%zu,\"ext_scan_cp\":%zu,"
           "\"legacy_primary_cp\":%zu,\"legacy_scan_cp\":%zu,\"primary_cache\":%zu,\"scan_cache\":%zu}}\n",
           HCI_MAX_AD_LENGTH, sizeof(struct hci_cp_le_set_ext_adv_data),
           sizeof(struct hci_cp_le_set_ext_scan_rsp_data), sizeof(struct hci_cp_le_set_adv_data),
           sizeof(struct hci_cp_le_set_scan_rsp_data), sizeof(((struct hci_dev *)0)->adv_data),
           sizeof(((struct hci_dev *)0)->scan_rsp_data));
    for (i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        one(&cases[i], false);
        one(&cases[i], true);
    }
    printf("{\"summary\":{\"cases\":%u,\"passed\":%u,\"failed\":%u,\"failed_assertions\":%u}}\n",
           count, count - failed_cases, failed_cases, failures);
    return failures ? 1 : 0;
}
'''
