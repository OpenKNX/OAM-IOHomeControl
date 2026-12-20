#!/usr/bin/env python3
"""Verify the expanded ETS channel tree after running producer with --Debug."""
from pathlib import Path
import argparse
import json
import re
import xml.etree.ElementTree as ET
import zipfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--project-root', type=Path, default=Path(__file__).resolve().parents[1])
parser.add_argument('--baseline', type=Path, help='optional expanded ETS XML from application 4.11')
args = parser.parse_args()
ROOT = args.project_root
NS = {"k": "http://knx.org/xml/project/20"}
tree = ET.parse(ROOT / "src/IoHomecontrol.debug.xml")
parents = {child: parent for parent in tree.iter() for child in parent}
parameters = {p.get("Id"): p for p in tree.findall(".//k:Static//k:Parameter", NS)}
refs = {p.get("Id"): p.get("RefId") for p in tree.findall(".//k:Static//k:ParameterRef", NS)}
objects = {o.get("Id"): o for o in tree.findall(".//k:Static//k:ComObject", NS)}
object_refs = {o.get("Id"): o.get("RefId") for o in tree.findall(".//k:Static//k:ComObjectRef", NS)}
sensor_objects = {
    'EnergyWh': ('13-10', '4 Bytes'), 'HotWaterWh': ('13-10', '4 Bytes'),
    'Outdoor': ('9-1', '2 Bytes'), 'Power': ('14-56', '4 Bytes'),
    'Occupancy': ('1-18', '1 Bit'), 'Detection': ('1-3', '1 Bit'),
    'Boost': ('1-1', '1 Bit'), 'Absence': ('1-1', '1 Bit'),
    'Target': ('9-1', '2 Bytes'), 'CentralHeating': ('1-1', '1 Bit'),
}
named_objects = {obj.get('Name'): obj for obj in objects.values()}
names_at_number = {}
for obj in objects.values():
    names_at_number.setdefault(obj.get('Number'), set()).add(obj.get('Name'))
assert sum(name.startswith('SNS_') for name in named_objects) == 160
for channel in range(1, 17):
    for offset, (signal, (dpt, size)) in enumerate(sensor_objects.items()):
        name = f'SNS_c{channel}{signal}'
        obj = named_objects[name]
        number = str(2010 + (channel - 1) * len(sensor_objects) + offset)
        assert obj.get('Number') == number and names_at_number[number] == {name}, name
        assert obj.get('DatapointType') == 'DPST-' + dpt and obj.get('ObjectSize') == size, name
        for flag in ('WriteFlag', 'ReadFlag', 'UpdateFlag', 'ReadOnInitFlag'):
            assert obj.get(flag) == 'Disabled', (name, flag)
        assert obj.get('CommunicationFlag') == obj.get('TransmitFlag') == 'Enabled', name
    model, = (param for param in parameters.values() if param.get('Name') == f'SNS_c{channel}Model')
    assert model.get('Value') == '0', channel
types = tree.findall(".//k:Static//k:ParameterType[@Name='SNSModel']", NS)
assert len(types) == 1
assert [x.get('Value') for x in types[0].findall('.//k:Enumeration', NS)] == list(map(str, range(7)))

if args.baseline:
    baseline_tree = ET.parse(args.baseline)
    baseline_numbers = {
        obj.get('Name'): obj.get('Number')
        for obj in baseline_tree.findall(".//k:Static//k:ComObject", NS)
    }
    assert baseline_numbers == {
        name: obj.get('Number') for name, obj in named_objects.items()
        if name in baseline_numbers or not name.startswith(('SNS_', 'ALR_', 'APM_', 'NAC_', 'TLM_'))
    }, 'Existing object numbers differ from the baseline'

dynamic = tree.find(".//k:Dynamic", NS)
pages = [p for p in dynamic.findall(".//k:ParameterBlock", NS)
         if re.fullmatch(r"IOHC_IOHCChannel\d+Page", p.get("Name", ""))]
assert len(pages) == 16, len(pages)
for page in pages:
    channel = int(re.search(r"Channel(\d+)Page", page.get("Name"))[1])
    enabled = parents[page]
    choice = parents[enabled]
    assert enabled.get("test") == ">0"
    selection = parameters[refs[choice.get("ParamRefId")]]
    assert selection.get("Name") == f"IOHC_c{channel}ChannelSelection"
    assert page.find("k:ParameterBlock[@Name='IOHC_ProductFunctions']", NS) is None
    products = page.find("k:ParameterBlock[@Name='IOHC_Functions']", NS)
    assert products.findall(".//k:ParameterBlock", NS) == []
    expert = page.find("k:ParameterBlock[@Name='IOHC_ExpertOptions']", NS)
    diagnostics = page.find("k:ParameterBlock[@Name='IOHC_Diagnostics']", NS)
    assert products is not None and expert is not None and diagnostics is not None
    assert expert.find(".//k:ParameterBlock[@Name='IOHC_Diagnostics']", NS) is None
    profile_tab = expert.find(".//k:ParameterBlock[@Name='IOHC_ExpertControllerProfile']", NS)
    profile_condition = parents[profile_tab]
    assert profile_condition.get("test") == "1"
    assert parameters[refs[parents[profile_condition].get("ParamRefId")]].get("Name") == f"IOHC_c{channel}ProtocolMode"
    for category in ('Overview', 'Sensors', 'Objects', 'Products'):
        assert diagnostics.find(f".//k:ParameterBlock[@Name='IOHC_Diagnostic{category}']", NS) is not None
    product_refs = [ref for ref in products.findall(".//k:ParameterRefRef", NS)
                    if parameters[refs[ref.get("RefId")]].get("Name").startswith(("PIC_", "PVX_"))]
    assert len(product_refs) == 4
    for ref in product_refs:
        ancestor = ref
        while ancestor is not products:
            parent = parents[ancestor]
            if parent.tag.endswith('choose') and parent.get('ParamRefId') in refs:
                parameter = parameters[refs[parent.get('ParamRefId')]]
                if parameter.get('Name') == f'IOHC_c{channel}DeviceType':
                    allowed = {int(v) for v in ancestor.get('test').split()}
                    name = parameters[refs[ref.get('RefId')]].get('Name')
                    assert allowed == ({25,26} if name.startswith('PIC_') else {18,21,22,23,30})
                    break
            ancestor = parent
        else:
            raise AssertionError('Product settings are missing their device-type condition')
    for ref in product_refs:
        param = parameters[refs[ref.get("RefId")]]
        assert re.match(rf"(?:PIC|PVX)_c{channel}(?!\d)", param.get("Name"))
    product_kos = [ref for ref in products.findall(".//k:ComObjectRefRef", NS)
                   if objects[object_refs[ref.get("RefId")]].get("Name").startswith(("PIC_", "PVX_"))]
    assert len(product_kos) == 12
    for ref in product_kos:
        obj = objects[object_refs[ref.get("RefId")]]
        assert re.match(rf"(?:PIC|PVX)_c{channel}(?!\d)", obj.get("Name"))
    # Evaluate the expanded KO tree as ETS sees a manual selection before hidden
    # category/feature calculations have provided values. This catches missing
    # movement objects even when all IDs and enum declarations are valid.
    def visible_objects(element, selection):
        if element.tag.endswith('choose'):
            name = parameters[refs[element.get('ParamRefId')]].get('Name')
            value = selection if name == f'IOHC_c{channel}ChannelSelection' else 0
            selected = [w for w in element if w.get('test') and
                        (value > int(w.get('test')[1:]) if w.get('test').startswith('>') else
                         str(value) in w.get('test').split())]
            return set().union(*(visible_objects(w, selection) for w in selected)) if selected else set()
        result = {objects[object_refs[element.get('RefId')]].get('Name')} if element.tag.endswith('ComObjectRefRef') else set()
        for child in element:
            result.update(visible_objects(child, selection))
        return result
    # Object names are checked below against their actual legacy declarations.
    base_suffixes = {objects[object_refs[r.get('RefId')]].get('Name') for r in page.findall('.//k:ComObjectRefRef', NS)
                     if r.get('RefId').endswith(('00001','00101','00201','00401','00501','01001','01801','01901')) and
                     objects[object_refs[r.get('RefId')]].get('Name').startswith(f'IOHC_CH{channel}')}
    for selection in (16,17,18,19,35,36):
        actual = visible_objects(page, selection)
        assert base_suffixes <= actual, (channel,selection,base_suffixes-actual)
        slats = {f'IOHC_CH{channel}Slat', f'IOHC_CH{channel}SlatFeedback'}
        assert (slats <= actual) == (selection in (16,18,35,36)), (channel,selection,actual)
    slat_branch = page.find(".//k:when[@test='16 18 35 36']", NS)
    assert slat_branch is not None
    assert parameters[refs[parents[slat_branch].get('ParamRefId')]].get('Name') == f'IOHC_c{channel}ChannelSelection'
    assert {objects[object_refs[r.get('RefId')]].get('Name') for r in slat_branch.findall('k:ComObjectRefRef', NS)} == {f'IOHC_CH{channel}Slat', f'IOHC_CH{channel}SlatFeedback'}
    assert not slat_branch.findall('k:choose', NS)
    battery_refs = [r for r in products.findall('.//k:ComObjectRefRef', NS)
                    if objects[object_refs[r.get('RefId')]].get('Name') == f'BAT_c{channel}Low']
    assert len(battery_refs) == 1
    battery_ko = objects[object_refs[battery_refs[0].get('RefId')]]
    assert int(battery_ko.get('Number')) == 1700+channel-1
    assert battery_ko.get('DatapointType') == 'DPST-1-5'
    assert battery_ko.get('WriteFlag') == battery_ko.get('UpdateFlag') == 'Disabled'
    for flag in ('ReadFlag','TransmitFlag','CommunicationFlag'):
        assert battery_ko.get(flag) == 'Enabled'
    branch = parents[battery_refs[0]]
    assert branch.get('test') == '1 2'
    assert parameters[refs[parents[branch].get('ParamRefId')]].get('Name') == f'BAT_c{channel}Mode'
    limitation_refs = [r for r in products.findall('.//k:ComObjectRefRef', NS)
                       if objects[object_refs[r.get('RefId')]].get('Name') == f'LIM_c{channel}Active']
    assert len(limitation_refs) == 1
    limitation_ko = objects[object_refs[limitation_refs[0].get('RefId')]]
    assert int(limitation_ko.get('Number')) == 1600+channel-1
    assert limitation_ko.get('DatapointType') == 'DPST-1-2'
    assert limitation_ko.get('WriteFlag') == 'Disabled'
    assert limitation_ko.get('UpdateFlag') == 'Disabled'
    for flag in ('ReadFlag','TransmitFlag','CommunicationFlag'):
        assert limitation_ko.get(flag) == 'Enabled'
    assert parameters[refs[parents[parents[limitation_refs[0]]].get('ParamRefId')]].get('Name') == f'LIM_c{channel}Enabled'
    ancestor = limitation_refs[0]
    while ancestor is not products:
        parent = parents[ancestor]
        if parent.tag.endswith('choose') and parent.get('ParamRefId') in refs:
            if parameters[refs[parent.get('ParamRefId')]].get('Name') == f'IOHC_c{channel}ProtocolMode':
                assert ancestor.get('test') == '0'
                break
        ancestor = parent
    else:
        raise AssertionError('Limitation KO not restricted to 2W')
    commissioning = page.find("k:ParameterBlock[@Name='IOHC_Commissioning']", NS)
    for ref in commissioning.findall(".//k:ParameterRefRef", NS):
        name = parameters[refs[ref.get("RefId")]].get("Name")
        assert not any(word in name for word in ("Recognition", "Sensor", "Object", "Context", "PairingDiag", "Imported")), name
assert not dynamic.findall(".//k:ParameterBlock[@Name='IOHC_ProductFunctions']", NS)
assert len(dynamic.findall(".//k:ParameterBlock[@Name='IOHC_ExpertOptions']", NS)) == 16
assert len(dynamic.findall(".//k:ParameterBlock[@Name='IOHC_Diagnostics']", NS)) == 16
# The speed object belongs to its own channel and appears only for 2W covers.
movement_pages = [ref for ref in dynamic.findall(".//k:ParameterRefRef", NS)
                  if re.fullmatch(r"MVS_c\d+MovementMode", parameters[refs[ref.get("RefId")]].get("Name"))]
assert len(movement_pages) == 16
movement_type = tree.find(".//k:ParameterType[@Name='MVSMovementMode']", NS)
assert {n.get("Value") for n in movement_type.findall(".//k:Enumeration", NS)} == {"0", "1", "2"}
assert not any(parameters[refs[ref.get("RefId")]].get("Name").endswith("SilentOperation")
               for ref in dynamic.findall(".//k:ParameterRefRef", NS))
for channel, movement in enumerate(movement_pages, 1):
    assert parameters[refs[movement.get("RefId")]].get("Name") == f"MVS_c{channel}MovementMode"
    assert movement.get("HelpContext") == "IOHC-Fahrmodus"
    expected_choices = {1}
    assert {int(v) for v in parents[movement].get("test").split()} == expected_choices
    protocol_when = parents[parents[parents[movement]]]
    assert protocol_when.get("test") == "0"
    assert parameters[refs[parents[protocol_when].get("ParamRefId")]].get("Name").endswith("ProtocolMode")
    functions = parents[parents[protocol_when]]
    assert functions.get("Name") == "IOHC_Functions"
    ko_refs = [ref for ref in functions.findall(".//k:ComObjectRefRef", NS)
               if objects[object_refs[ref.get("RefId")]].get("Name") == f"MVS_c{channel}MovementMode"]
    assert len(ko_refs) == 1
    ko_ref = ko_refs[0]
    obj = objects[object_refs[ko_ref.get("RefId")]]
    assert int(obj.get("Number")) == 1200 + channel - 1
    assert obj.get("DatapointType") == "DPST-5-10"
    assert parents[ko_ref].get("test") == "1"
# Every exact profile exposes only its named and supported MP/FP functions.
registry=(ROOT / "lib/OFM-IOHomeControl/src/protocol/IoHomeProfileRegistry.cpp").read_text().split("constexpr IoHomeParameterAlias")[0]
profile_maps={}
for code, args in re.findall(r'profile\((0x[0-9A-F]+), "[^\"]+", (.*?)\)',registry,re.S):
    semantics=(re.findall(r'S::(\w+)',args)+['Unsupported']*4)[:4]
    values={i:name for i,name in enumerate(semantics) if name!='Unsupported'}
    packed=int(code,16)
    if packed==0x0082:values[9]='ProjectionAngle'
    if packed==0x0241:values[1]='WindowSecurityMode'
    profile_maps[packed]=values
for page in pages:
    channel=int(re.search(r"Channel(\d+)Page",page.get("Name"))[1])
    functions=page.find("k:ParameterBlock[@Name='IOHC_Functions']",NS)
    selectors=[choose for choose in functions.findall('.//k:choose',NS)
               if parameters[refs[choose.get('ParamRefId')]].get('Name')==f'PRF_c{channel}ProfileCode'
               and choose.find("k:when[@test='0']",NS) is not None]
    assert len(selectors)==1
    selector=selectors[0]
    assert parents[selector].get('test')=='1'
    assert parameters[refs[parents[parents[selector]].get('ParamRefId')]].get('Name')==f'PRF_c{channel}Enabled'
    assert {int(w.get('test')) for w in selector.findall('k:when',NS)} == {0,*profile_maps}
    for packed, values in profile_maps.items():
        branch=selector.find(f"k:when[@test='{packed}']",NS)
        numbers=[]
        for ref in branch.findall('k:ComObjectRefRef',NS):
            obj=objects[object_refs[ref.get('RefId')]]
            numbers.append(int(obj.get('Number'))-(1300+18*(channel-1)))
        expected=[]
        for index,semantic in values.items():
            slot=(0,1,2,3,9).index(index)
            binary=index==0 and (packed&63==58 or semantic in ('LockState','SwitchState'))
            if semantic not in ('ProjectionAngle','WindowSecurityMode'):expected.append(16 if binary else slot*3)
            expected.extend([17 if binary else slot*3+1,slot*3+2])
        assert numbers==expected,(channel,packed,numbers,expected)
        if packed==0x0241:
            security=branch.findall('k:ComObjectRefRef',NS)[-2]
            ref_id=security.get('RefId')
            object_ref=tree.find(f".//k:Static//k:ComObjectRef[@Id='{ref_id}']",NS)
            assert object_ref.get('DatapointType')=='DPST-5-10'
    assert not functions.findall('.//k:ParameterBlock',NS)
help_topics = {n.get("HelpContext") for n in dynamic.iter() if n.get("HelpContext", "").startswith("IOHC-")}
for channel in tree.findall(".//k:Channel[@Name='IOHC_Global']", NS):
    for ref in channel.findall(".//k:ParameterRefRef", NS):
        assert ref.get("HelpContext"), ref.get("RefId")
help_source = ROOT / "lib/OFM-IOHomeControl/src/Baggages/Help_de"
for topic in help_topics:
    assert (help_source / f"{topic}.md").is_file(), topic
archives = list((ROOT / "src/IoHomecontrol.baggages").rglob("Help_de.zip"))
archives.extend((ROOT / "release/data").glob("*.baggages/**/Help_de.zip"))
assert any(help_topics <= {Path(name).stem for name in zipfile.ZipFile(archive).namelist()}
           for archive in archives), "Generated help archive lacks channel help"
print(f"16 channel trees and {len(help_topics)} contextual help topics verified")

# Application 4.6 appends heating objects; historical channel ABI stays fixed.
if any(o.get("Name", "").startswith("HTG_") for o in objects.values()):
    header = (ROOT / "include/knxprod.h").read_text()
    definitions = dict(re.findall(r"^#define\s+(\w+)\s+([^\s/]+)", header, re.MULTILINE))
    baseline = json.loads((ROOT / "lib/OFM-IOHomeControl/test/compatibility-baseline.json").read_text())
    for name, expected in baseline.items():
        assert definitions.get(name) == expected, (name, expected, definitions.get(name))
    assert definitions["HTG_KoBlockOffset"] == "1800"
    assert definitions["HTG_KoBlockSize"] == "10"
    assert definitions["HTG_ParamBlockSize"] == "3"
    assert definitions["HTG_ChannelCount"] == "16"
    dpts = ("9-1", "9-1", "5-10", "5-10", "1-11", "1-19", "1-3", "1-3", "9-1", "1-17")
    for channel in range(1,17):
        base = 1800 + 10*(channel-1)
        bank = {int(o.get("Number"))-base:o for o in objects.values()
                if base <= int(o.get("Number")) < base+10}
        assert set(bank) == set(range(10)), channel
        for index, obj in bank.items():
            assert obj.get("DatapointType") == "DPST-"+dpts[index], (channel,index)
            assert obj.get("WriteFlag") == ("Enabled" if index in (6,9) else "Disabled")
        for ref in dynamic.findall(".//k:ComObjectRefRef",NS):
            obj = objects[object_refs[ref.get("RefId")]]
            if not (base <= int(obj.get("Number")) < base+10):
                continue
            guards=set()
            ancestor=ref
            while ancestor in parents:
                parent=parents[ancestor]
                if parent.tag.endswith("choose") and parent.get("ParamRefId") in refs:
                    name=parameters[refs[parent.get("ParamRefId")]].get("Name")
                    if ancestor.get("test")=="1":guards.add(name)
                ancestor=parent
            assert {f"HTG_c{channel}Qualified",f"HTG_c{channel}Enabled"} <= guards, (channel,guards)
        legacy_base=600+25*(channel-1)
        for ref in dynamic.findall(".//k:ComObjectRefRef",NS):
            obj=objects[object_refs[ref.get("RefId")]]
            offset=int(obj.get("Number"))-legacy_base
            if offset not in (20,21,22,23,24):continue
            assert offset!=23, "Unqualified presence writer must stay hidden"
            qualified=False;ancestor=ref
            while ancestor in parents:
                parent=parents[ancestor]
                if parent.tag.endswith("choose") and parent.get("ParamRefId") in refs:
                    name=parameters[refs[parent.get("ParamRefId")]].get("Name")
                    qualified|=name==f"IOHC_c{channel}HeatingQualified" and ancestor.get("test")=="1"
                ancestor=parent
            assert qualified,(channel,obj.get("Name"))
    print(f"Heating bank: 160 KOs and legacy controls profile gated; {len(baseline)} legacy layout constants preserved")

# 4.7 extends a separate bank; every numeric 4.6 ABI constant remains fixed.
if any(o.get("Name", "").startswith("HAW_") for o in objects.values()):
    baseline46=json.loads((ROOT/"lib/OFM-IOHomeControl/test/compatibility-46-baseline.json").read_text())
    # Module versions evolve independently. The timer lock fields were already
    # widened in OGM-Common before the 4.12 SNS addition.
    changed_since_46 = {"MAIN_ParameterSize", "LOG_fOLockEnabledMask", "LOG_fOLockEnabledShift"}
    legacy_layout = {name: expected for name, expected in baseline46.items()
                     if name not in changed_since_46 and not name.endswith("_ModuleVersion")}
    for name, expected in legacy_layout.items():
        assert definitions.get(name) == expected, (name, expected, definitions.get(name))
    assert definitions["HAW_KoBlockOffset"]=="1960" and definitions["HAW_KoBlockSize"]=="3"
    assert definitions["HTG_cAgiliaHomeAwayMask"]=="0x20"
    parameter_size = next((size for bank, size in (
        ("TLM", "15021"), ("NAC", "14877"), ("APM", "14845"), ("ALR", "14829"), ("OWT", "14813"), ("FAV", "14797"), ("MAN", "14781")
    ) if f"{bank}_KoBlockOffset" in definitions), "14749")
    assert definitions["MAIN_ParameterSize"] == parameter_size
    for channel in range(1,17):
        base=1960+3*(channel-1)
        bank={int(o.get("Number"))-base:o for o in objects.values() if base<=int(o.get("Number"))<base+3}
        assert set(bank)=={0,1,2}
        for index,obj in bank.items():
            assert obj.get("DatapointType")==("DPST-5-10" if index==2 else "DPST-1-1")
            assert obj.get("WriteFlag")==("Enabled" if index==0 else "Disabled")
        for ref in dynamic.findall(".//k:ComObjectRefRef",NS):
            obj=objects[object_refs[ref.get("RefId")]]
            if not base<=int(obj.get("Number"))<base+3:continue
            guards=set();ancestor=ref
            while ancestor in parents:
                parent=parents[ancestor]
                if parent.tag.endswith("choose") and parent.get("ParamRefId") in refs and ancestor.get("test")=="1":
                    guards.add(parameters[refs[parent.get("ParamRefId")]].get("Name"))
                ancestor=parent
            assert {f"HTG_c{channel}Qualified",f"HTG_c{channel}Enabled",f"HTG_c{channel}AgiliaHomeAway"}<=guards,(channel,guards)
    print(f"Home/Away: 48 append-only KOs; {len(legacy_layout)} application 4.6 layout constants preserved")

# Append-only A/M and automatic-command banks preserve all earlier KO numbers.
if "MAN_KoBlockOffset" in definitions:
    assert definitions["MAN_KoBlockOffset"]=="2170" and definitions["MAN_KoBlockSize"]=="2"
    assert definitions["AUT_KoBlockOffset"]=="2202" and definitions["AUT_KoBlockSize"]=="3"
    assert definitions["MAN_ParamBlockOffset"]=="14749" and definitions["MAN_ParamBlockSize"]=="1"
    assert definitions["AUT_ParamBlockOffset"]=="14765" and definitions["AUT_ParamBlockSize"]=="1"
    for channel in range(16):
        manual={int(o.get("Number"))-2170-2*channel:o for o in objects.values() if 2170+2*channel<=int(o.get("Number"))<2172+2*channel}
        automatic={int(o.get("Number"))-2202-3*channel:o for o in objects.values() if 2202+3*channel<=int(o.get("Number"))<2205+3*channel}
        assert set(manual)=={0,1} and set(automatic)=={0,1,2}
        for obj in manual.values():
            assert obj.get("DatapointType")=="DPST-1-2" and obj.get("ReadFlag")=="Disabled" and obj.get("WriteFlag")=="Disabled"
        assert automatic[2].get("DatapointType")=="DPST-5-1" and automatic[2].get("WriteFlag")=="Enabled"
        for index in (0,1):
            assert automatic[index].get("DatapointType")=="DPST-1-2" and automatic[index].get("WriteFlag")=="Disabled"
    print("Optional A/M and automatic position banks: nonoverlapping numbers, DPTs and legacy ABI verified")

assert definitions["AUT_cEnabledMask"] == "0x80"
assert definitions["AUT_cPollPriority"] == "0" and definitions["AUT_cPollPriorityMask"] == "0x40"
assert definitions["IOHC_cOneWayWhiteLedFast"] == "61" and definitions["IOHC_cOneWayWhiteLedFastMask"] == "0x02"
params_by_name = {param.get("Name"): param for param in parameters.values()}
for channel in range(1, 17):
    for name in (f"AUT_c{channel}PollPriority", f"IOHC_c{channel}OneWayWhiteLedFast"):
        assert params_by_name[name].get("Value") == "0", name
print("Priority polling and White LED FP1 use reserved bits and default to off")

if "OWS_KoBlockOffset" in definitions:
    assert definitions["IOHC_cOneWayProgGuard"]=="61" and definitions["IOHC_cOneWayProgGuardMask"]=="0x04"
    assert definitions["OWS_KoBlockOffset"]=="2250" and definitions["OWS_KoBlockSize"]=="3"
    assert definitions["IOHC_cOneWayStateMode"]=="61" and definitions["IOHC_cOneWayStateModeMask"]=="0x18"
    for channel in range(16):
        bank={int(o.get("Number"))-2250-3*channel:o for o in objects.values() if 2250+3*channel<=int(o.get("Number"))<2253+3*channel}
        assert set(bank)=={0,1,2}
        assert bank[1].get("DatapointType")=="DPST-1-2"
        assert bank[0].get("DatapointType")==bank[2].get("DatapointType")=="DPST-5-1"
        assert all(o.get("WriteFlag")=="Disabled" and o.get("ReadFlag")=="Disabled" for o in bank.values())
    print("One-way estimates are append-only, output-only and explicitly labelled")

if "FAV_KoBlockOffset" in definitions:
    assert definitions["FAV_KoBlockOffset"]=="2300" and definitions["FAV_KoBlockSize"]=="5"
    assert definitions["FAV_ParamBlockOffset"]=="14781" and definitions["FAV_ParamBlockSize"]=="1"
    for channel in range(16):
        bank={int(o.get("Number"))-2300-5*channel:o for o in objects.values() if 2300+5*channel<=int(o.get("Number"))<2305+5*channel}
        assert set(bank)=={0,1,2,3,4}
        assert bank[0].get("DatapointType")==bank[2].get("DatapointType")=="DPST-5-1"
        assert bank[1].get("DatapointType")=="DPST-1-1" and bank[3].get("DatapointType")=="DPST-1-2"
        assert all(obj.get("WriteFlag")==("Enabled" if index<2 else "Disabled") for index,obj in bank.items())
    print("Favorite store/readback banks: separate inputs, validity and qualified model gate")

if "OWT_KoBlockOffset" in definitions:
    assert definitions["OWT_ParamBlockOffset"] == "14797" and definitions["OWT_ParamBlockSize"] == "1"
    assert definitions["OWT_KoBlockOffset"] == "2380" and definitions["OWT_KoBlockSize"] == "3"
    assert definitions["IOHC_cOneWayExteriorTilt"] == "61" and definitions["IOHC_cOneWayExteriorTiltMask"] == "0x01"
    for channel in range(1, 17):
        assert params_by_name[f"IOHC_c{channel}OneWayExteriorTilt"].get("Value") == "0"
        assert params_by_name[f"OWT_c{channel}WithPosition"].get("Value") == "0"
        base = 2380 + 3 * (channel - 1)
        tilt = [next(o for o in objects.values() if int(o.get("Number")) == base+i) for i in range(3)]
        assert [o.get("WriteFlag") for o in tilt] == ["Enabled", "Disabled", "Disabled"]
        assert [o.get("DatapointType") for o in tilt] == ["DPST-5-1", "DPST-5-1", "DPST-1-2"]
    print("Optional 1W tilt uses a separate append-only bank and defaults to off")

if "FAV_cSuneaMask" in definitions and "LIM_cCvpRainOverrideMask" in definitions:
    assert definitions["FAV_cSuneaMask"] == definitions["LIM_cCvpRainOverrideMask"] == "0x40"
    for channel in range(1, 17):
        assert params_by_name[f"FAV_c{channel}Sunea"].get("Value") == "0"
        assert params_by_name[f"LIM_c{channel}CvpRainOverride"].get("Value") == "0"
    print("Sunea clear and CVP override use reserved bits and default to off")

if "ALR_KoBlockOffset" in definitions:
    assert definitions["ALR_KoBlockOffset"] == "2430" and definitions["ALR_KoBlockSize"] == "4"
    assert definitions["ALR_ParamBlockSize"] == "1"
    forecast_objects = {"Icon": "5-10", "Minimum": "9-1", "Maximum": "9-1", "Apply": "1-1"}
    for channel in range(1, 17):
        enabled = params_by_name[f"ALR_c{channel}ForecastEnabled"]
        assert enabled.get("Value") == "0"
        for offset, (name, dpt) in enumerate(forecast_objects.items()):
            name = f"ALR_c{channel}{name}"
            obj = named_objects[name]
            number = str(2430 + 4*(channel-1) + offset)
            assert obj.get("Number") == number and names_at_number[number] == {name}
            assert obj.get("DatapointType") == "DPST-" + dpt
            assert obj.get("WriteFlag") == "Enabled"
            assert all(obj.get(flag) == "Disabled" for flag in ("ReadFlag", "TransmitFlag", "ReadOnInitFlag"))
            refs_for_object = [ref for ref in dynamic.iter() if object_refs.get(ref.get("RefId")) == obj.get("Id")]
            ref, = refs_for_object
            when = parents[ref]
            assert when.get("test") == "1" and refs[parents[when].get("ParamRefId")] == enabled.get("Id")
    print("Allure forecast inputs use an append-only bank and require explicit opt-in")


if "APM_KoBlockOffset" in definitions:
    assert definitions["APM_KoBlockOffset"] == "2500" and definitions["APM_KoBlockSize"] == "21"
    assert definitions["APM_ParamBlockOffset"] == "14829"
    for channel in range(1, 17):
        model = params_by_name[f"APM_c{channel}Model"]
        assert model.get("Value") == "0"
        prefix = f"APM_c{channel}"
        bank = [next(iter(names_at_number[str(2500 + 21*(channel-1) + offset)])) for offset in range(21)]
        assert all(name.startswith(prefix) for name in bank)
        assert bank[0] == prefix + "Water" and bank[-1] == prefix + "Valid"
        for name in bank:
            assert named_objects[name].get("WriteFlag") == "Disabled"
    print("Appliance measurements append 21 output objects per channel and default to off")


if "NAC_KoBlockOffset" in definitions:
    assert definitions["NAC_KoBlockOffset"] == "2840" and definitions["NAC_KoBlockSize"] == "4"
    assert definitions["NAC_ParamBlockOffset"] == "14845"
    for channel in range(1, 17):
        enable = params_by_name[f"NAC_c{channel}Enabled"]
        duration = params_by_name[f"NAC_c{channel}Duration"]
        assert enable.get("Value") == "0" and duration.get("Value") == "1"
        for offset, (name, dpt) in enumerate((("Target", "9-1"), ("Cancel", "1-1"),
                                               ("Mode", "5-10"), ("Status", "5-10"))):
            full_name = f"NAC_c{channel}{name}"
            obj = named_objects[full_name]
            number = str(2840 + 4*(channel-1) + offset)
            assert obj.get("Number") == number and names_at_number[number] == {full_name}
            assert obj.get("DatapointType") == "DPST-" + dpt
            assert obj.get("WriteFlag") == ("Disabled" if name == "Status" else "Enabled")
            ref, = (r for r in dynamic.iter() if object_refs.get(r.get("RefId")) == obj.get("Id"))
            enable_when = parents[ref]
            assert enable_when.get("test") == "1" and refs[parents[enable_when].get("ParamRefId")] == enable.get("Id")
    print("Naia control inputs are append-only and disabled by default")

if "TLM_KoBlockOffset" in definitions:
    assert definitions["TLM_KoBlockOffset"] == "2904" and definitions["TLM_KoBlockSize"] == "7"
    assert definitions["TLM_ParamBlockOffset"] == "14877"
    for channel in range(1, 17):
        prefix = f"TLM_c{channel}"
        for parameter in ("AmySender", "AllureSender", "TiltEstimate"):
            assert params_by_name[prefix + parameter].get("Value") == "0"
        for offset, (name, dpt) in enumerate((
            ("AlfeaHeatingTarget", "9-1"), ("AlfeaHeatingTargetValid", "1-2"),
            ("AdelisCentralHeatingValid", "1-2"), ("AmyTemperature", "9-1"), ("AmyTemperatureValid", "1-2"),
            ("TiltEstimate", "5-1"), ("TiltEstimateValid", "1-2"),
        )):
            obj = named_objects[prefix + name]
            assert obj.get("Number") == str(2904 + (channel - 1) * 7 + offset)
            assert obj.get("DatapointType") == "DPST-" + dpt
            assert obj.get("WriteFlag") == "Disabled" and obj.get("TransmitFlag") == "Enabled"
            assert any(object_refs.get(ref.get("RefId")) == obj.get("Id")
                       for ref in dynamic.findall(".//k:ComObjectRefRef", NS)), prefix + name
    print("Telemetry appends seven read-only objects per channel; sender and tilt settings default to off")
